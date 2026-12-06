"""Own image blocks, snapshots and display files for one open document."""

from contextlib import suppress
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import tempfile
from threading import Thread
from uuid import uuid4

import numpy as np

from pipe_engine.algorithms.color_matching import SCHEMAS as COLOR_MATCHING
from pipe_engine.core import native_worker
from pipe_engine.core.cache import size
from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.core.task import Task
from pipe_engine.imaging.snapshots import Snapshots
from pipe_engine.imaging import io
from pipe_engine.imaging import compositor
from pipe_engine.imaging.pyramid import Pyramid
from pipe_engine.imaging.region import integer, parse_region
from pipe_engine.imaging.storage import BlockStore
from pipe_engine.protocol.request import Request


class Session:
    def __init__(self, workspace, options, session_id=None, restored=None):
        self.id = session_id or uuid4().hex
        self.root = restored or Path(tempfile.mkdtemp(prefix="session-", dir=workspace))
        record = json.loads((restored / "session.json").read_text(encoding="utf-8")) if restored else {}
        self.store = BlockStore(self.root / "blocks", options["tile_size"], options["budget"],
                                options["memory_cache"], existing=bool(restored))
        self.store.size = record.get("tileSize", self.store.size)
        self.pyramid = Pyramid(self.root / "pyramid", self.store)
        self.snapshots = Snapshots(self.root / "index.sqlite", self.store, existing=bool(restored))
        if restored:
            self.snapshots.retain(self.snapshots.get().id, [])
        self.source = self.fingerprint = self.saved_path = None
        if record:
            self.source, self.saved_path = Path(record["source"]), Path(record["savedPath"])
            self.fingerprint = tuple(record["fingerprint"])
            self.saved_fingerprint = tuple(record["savedFingerprint"])
        self.preserve = options["preserve"]
        self.composition = options["composition"]
        self.preview = None
        self.warming = None
        self.warm_task = None
        self.display_worker = None
        self.color_reference = None
        self.reference_path = self.root / "color-reference.npz"

    def remember(self):
        record = dict(source=str(self.source), savedPath=str(self.saved_path), tileSize=self.store.size,
                      fingerprint=self.fingerprint,
                      savedFingerprint=getattr(self, "saved_fingerprint", self.fingerprint))
        pending = self.root / "session.tmp"
        with pending.open("w", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(self.root / "session.json")

    def open(self, params, task, final=True):
        self.source = io.path_param(params, "input")
        self.saved_path = self.source
        task.phase("opening", "Reading image header")
        with io.vips_errors():
            self.fingerprint = io.signature(self.source)
            if final:
                task.phase("preview", "Generating first preview")
                self.preview = self.native(task, "preview", source=str(self.source), page=params.get("page", 0),
                                           pyramid=str(self.pyramid.root), width=1024, height=1024)
                task.send("task.phase", dict(phase="preview", message="Source preview is ready",
                                             sourcePreview=dict(self.preview), **task.elapsed()))
            task.phase("importing", "Importing disk blocks")
            task.progress(None, "Waiting for image decoder")
            imported = self.native(task, "import", source=str(self.source), page=params.get("page", 0))
            io.check_source(self.source, self.fingerprint)
            with task.commit(final):
                self.snapshots.add(imported["meta"], imported["blocks"], "open", initial=True)
                if final:
                    self.remember()
        result = self.state()
        if final:
            self.preview["version"] = result["version"]
            result["preview"] = self.preview
            self.warm()
        return result

    def native(self, task, action, **values):
        try:
            free = self.store.budget - size(self.root.parent)
            if free < 0:
                raise EngineError("RESOURCE_EXHAUSTED", "Workspace storage budget exceeded")
            if action == "encode":
                needed = values["version"]["meta"]["estimatedDecodedBytes"]
                if needed > free:
                    raise EngineError("RESOURCE_EXHAUSTED", "Insufficient workspace budget for encoding")
                if needed > shutil.disk_usage(self.root).free:
                    raise EngineError("DISK_FULL", "Insufficient space for the encoding buffer")
            return self.run_native(task, action, budget=free + size(self.store.root), **values)
        except Exception:
            self.snapshots.collect(self.snapshots.references())
            raise

    def run_native(self, task, action, budget=None, **values):
        return native_worker.run(task, self.root, action, blocks=str(self.store.root),
                                 tile=self.store.size, budget=self.store.budget if budget is None else budget,
                                 cache=self.store.cache_budget, **values)

    def warm(self):
        version = self.snapshots.get()
        if max(version.meta["width"], version.meta["height"]) <= self.store.size:
            return
        task = self.warm_task = Task(Request("pyramid", "image.preview", {}, self.id, version.id),
                                     lambda _: None)

        def build():
            try:
                self.run_native(task, "warm", version=asdict(version), pyramid=str(self.pyramid.root))
            except (EngineError, OSError, ValueError):
                # Display commands can regenerate any tile which was not cached.
                return
        self.warming = Thread(target=build)
        self.warming.start()

    def pause_warm(self):
        if self.warming is not None:
            self.warm_task.terminate()
            self.warming.join()
            self.warming = None
            self.warm_task = None
            for path in self.pyramid.root.glob(".*.tmp"):
                path.unlink(missing_ok=True)

    def display(self, task, version, action, **values):
        if self.display_worker is None:
            self.display_worker = native_worker.DisplayWorker()
        try:
            return self.run_native(task, action, version=asdict(version), pyramid=str(self.pyramid.root),
                                   display=self.display_worker, **values)
        except BaseException:
            self.close_display()
            task.check()
            raise

    def close_display(self):
        if self.display_worker is not None:
            self.display_worker.close()
            self.display_worker = None

    def state(self, version=None):
        snapshot = self.snapshots.get(version)
        state = dict(self.snapshots.state(snapshot.id), sessionId=self.id, path=str(self.saved_path),
                     image=io.public_info(snapshot.meta))
        if self.color_reference and self.color_reference["version"] == snapshot.id and self.reference_path.is_file():
            state.update(colorReferenceId=self.color_reference["id"], colorReferenceRegion=self.color_reference["region"])
        return state

    def version(self, expected=None, require=False):
        if require or expected is not None:
            integer(expected, "baseVersion", 1)
        return self.snapshots.get(expected)

    def retain(self, expected, keep):
        selected = self.version(expected, require=True)
        self.pause_warm()
        self.snapshots.retain(selected.id, keep)
        retained = {selected.id, *keep}
        if self.color_reference and self.color_reference["version"] not in retained:
            with suppress(OSError):
                self.reference_path.unlink(missing_ok=True)
            self.color_reference = None
        for path in self.pyramid.root.glob("preview-*-*-*.png"):
            identifier = path.name.split("-")[1]
            if identifier.isdecimal() and int(identifier) not in retained:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        self.warm()
        return self.state(selected.id)

    def edit(self, params, expected, task, require=True):
        source = self.version(expected, require)
        region = parse_region(params.get("region"), source.meta["width"], source.meta["height"])
        operation = params.get("operation")
        parameters = params.get("parameters", {})
        reference = None
        if isinstance(parameters, dict) and parameters.get("referenceMode") in (None, "ai_context"):
            record = self.color_reference
            if (record and record["version"] == source.id and record["region"] == region.payload()
                    and record["id"] == parameters.get("referenceId") and self.reference_path.is_file()):
                reference = str(self.reference_path)
        self.pause_warm()
        task.phase("processing", "Editing image")
        task.progress(None, "Waiting for image worker")
        try:
            result = self.native(task, "edit", tool=operation, version=asdict(source),
                                 region=region.payload(), parameters=parameters, reference=reference)
            task.phase("committing", "Committing image version")
            with task.commit(require):
                if isinstance(operation, str) and operation in COLOR_MATCHING and result["blocks"] == source.blocks:
                    return self.state(source.id)
                version = self.snapshots.add(result["meta"], result["blocks"], operation)
        finally:
            self.snapshots.collect(self.snapshots.references())
        invalidated = {"type": "full"} if operation == "crop" else region.payload()
        return dict(self.state(version), invalidatedRegion=invalidated)

    def ai_edit(self, models, model, params, expected, task, require=True):
        source = self.version(expected, require)
        region = parse_region(params.get("region"), source.meta["width"], source.meta["height"])
        task.phase("preparing", "Preparing AI region")
        composition = params.get("composition", {})
        if not isinstance(composition, dict):
            raise invalid("composition must be an object")
        box, pixels, mask, feather, alignment, color_match = compositor.prepare(
            source, self.store, region, dict(self.composition, **composition), model.backend)
        operation = params["operation"]
        generated, matte, metrics = models.generate(model, operation, params, pixels, mask, self.root, task)
        task.phase("compositing", "Mapping AI result to the source image")
        self.pause_warm()
        try:
            with tempfile.TemporaryDirectory(prefix="compose-", dir=self.root) as name:
                payload = Path(name) / "payload.npz"
                samples = Path(name) / "reference.npz"
                np.savez(payload, generated=generated, source=pixels, mask=mask)
                result = self.native(task, "composite", version=asdict(source), region=region.payload(),
                                     box=box, payload=str(payload), alignment=alignment,
                                     color_match=color_match, matte=matte, feather=feather,
                                     reference_output=str(samples) if require else None)
                task.phase("committing", "Committing AI edit")
                with task.commit(require):
                    version = self.snapshots.add(result["meta"], result["blocks"], f"ai.{operation}")
                    if samples.is_file():
                        try:
                            samples.replace(self.reference_path)
                        except OSError:
                            pass
                        else:
                            self.color_reference = dict(id=uuid4().hex, version=version, source=source.id,
                                                        region=region.payload(), box=box)
        finally:
            self.snapshots.collect(self.snapshots.references())
        return dict(self.state(version), invalidatedRegion={"type": "full"} if result["meta"]["channels"] != source.meta["channels"]
                    else region.payload(), inference=metrics)

    def save(self, params, task, save_as=True, expected=None):
        source = self.version(expected)
        output = io.path_param(params, "output") if save_as else self.saved_path
        if output.is_relative_to(self.root.parent):
            raise invalid("Output must be outside the engine cache directory")
        if output == self.source and source.meta["pageCount"] > 1:
            raise invalid("A single page cannot overwrite a multipage source")
        if output == self.saved_path and self.saved_path != self.source:
            io.check_source(output, self.saved_fingerprint)
        guard_path = self.saved_path if output == self.saved_path else self.source
        fingerprint = (self.saved_fingerprint if guard_path != self.source else self.fingerprint)
        task.phase("saving", "Encoding image")
        journal = self.root / "pending-save.json"

        def prepare(version, store, raw, pending, fmt, parameters, active_task):
            with journal.open("w", encoding="utf-8") as stream:
                json.dump(dict(path=str(pending), identity=io.signature(pending)[:2]), stream)
                stream.flush()
                os.fsync(stream.fileno())
            return self.native(active_task, "encode", version=asdict(version), raw=str(raw),
                               pending=str(pending), format=fmt, parameters=parameters)

        try:
            with io.vips_errors():
                result = io.save(source, self.store, self.root / "export.raw",
                                 output, dict({"preserveMetadata": self.preserve}, **params), task,
                                 guard_path, fingerprint, prepare=prepare)
        finally:
            journal.unlink(missing_ok=True)
        self.saved_path = output
        self.saved_fingerprint = io.signature(output)
        if output == self.source:
            self.fingerprint = self.saved_fingerprint
        self.snapshots.mark_saved(source.id)
        if (self.root / "session.json").is_file():
            self.remember()
        return dict(self.state(source.id), **{key: value for key, value in result.items() if key != "path"})

    def close(self, keep=None):
        self.pause_warm()
        self.close_display()
        self.snapshots.db.close()
        if keep is None:
            shutil.rmtree(self.root)
        else:
            for child in self.root.iterdir():
                if child != keep.parent:
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
            for child in keep.parent.iterdir():
                if child != keep:
                    child.unlink()
