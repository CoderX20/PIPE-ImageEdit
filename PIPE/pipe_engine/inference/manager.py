"""Discover models, manage native sessions and map backend output to the ROI."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import RLock, Timer

import numpy as np
from PIL import Image

from pipe_engine.core.config import read_object
from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.core.paths import APP_ROOT
from pipe_engine.imaging.io import flag, path_param
from pipe_engine.inference import manifest
from pipe_engine.inference import weight_files
from pipe_engine.inference.backends import mock, onnx, sd_cpp

OPERATIONS = {
    "restore": {"restoration", "mask_inpaint", "instruction_edit", "image_to_image"},
    "custom": {"instruction_edit", "image_to_image"},
    "remove_object": {"mask_inpaint", "instruction_edit"},
    "remove_watermark": {"mask_inpaint", "instruction_edit"},
    "replace_object": {"instruction_edit"},
    "replace_background": {"instruction_edit"},
    "remove_background": {"segmentation", "matting"},
}


class Models:
    def __init__(self, registry, options):
        self.registry = registry
        self.threads = options["threads"]
        self.idle_seconds = options["model_idle_seconds"]
        self.default = options["default_model"]
        self.builtin_error = None
        try:
            self.builtin = manifest.builtin(APP_ROOT)
        except (EngineError, OSError) as error:
            self.builtin, self.builtin_error = None, str(error)
        self.worker = self.loaded = self.loaded_info = self.timer = None
        self.lock = RLock()

    def backends(self):
        configured = bool(self.builtin) or any(entry["backend"] == "stable-diffusion.cpp"
                                                for entry in self.list())
        return [mock.INFO, dict(id="onnx", available=onnx.available(), provider="CPUExecutionProvider"),
                dict(id="stable-diffusion.cpp", available=configured, lifecycle="per_task")]

    def paths(self):
        if not self.registry.exists():
            return {}
        with closing(sqlite3.connect(self.registry)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='models'").fetchone() is None:
                return {}
            return {identifier: self.registry.parent / path
                    for identifier, path in db.execute("SELECT id, path FROM models")}

    def validate_backend(self, identifier):
        if identifier == "onnx":
            onnx.validate()
        if identifier == "stable-diffusion.cpp":
            if self.builtin:
                sd_cpp.validate_cli(self.builtin)
                return
            models = [entry["id"] for entry in self.list() if entry["backend"] == identifier
                      and entry["status"] != "invalid"]
            if not models:
                raise EngineError("CAPABILITY_MISSING", "No stable-diffusion.cpp executable is configured")
            sd_cpp.validate_cli(self.find(models[0]))

    def find(self, identifier):
        if not isinstance(identifier, str):
            raise invalid("id or modelId is required")
        paths = self.paths()
        if identifier in paths:
            model = manifest.from_file(paths[identifier])
            if model.id != identifier:
                raise manifest.bad("Registered manifest id has changed")
            return model
        if self.builtin and identifier == self.builtin.id:
            return self.builtin
        if identifier == "flux2-klein-4b" and self.builtin_error:
            raise manifest.bad(self.builtin_error)
        raise EngineError("MODEL_INVALID", f"Unknown model: {identifier}")

    def info(self, model):
        with self.lock:
            state = "loaded" if self.loaded == model and self.worker.child.poll() is None else "ready"
        return dict(model.info(), status=state)

    @staticmethod
    def config_info(data, root):
        files = data.get("files")
        weights = (files.get("diffusionModel") or files.get("model")) if isinstance(files, dict) else None
        path = str((root / weights).resolve()) if isinstance(weights, str) and weights and "\x00" not in weights else None
        return dict(displayName=data.get("displayName"), variant=data.get("variant"), weightsPath=path)

    def checked_info(self, model):
        if model.backend == "onnx":
            onnx.validate()
        else:
            sd_cpp.validate_cli(model)
        weights = model.files.get("diffusionModel", model.files.get("model"))
        return dict(self.info(model), weightsPath=str(weights), protected=model is self.builtin)

    def list(self, check=False):
        items = [mock.MODEL]
        if self.builtin:
            try:
                items.append(self.checked_info(self.builtin) if check else self.info(self.builtin))
            except EngineError as error:
                items.append(dict(self.info(self.builtin), status="invalid", error=str(error),
                                  errorCode=error.code, protected=True,
                                  weightsPath=str(self.builtin.files["diffusionModel"])))
        elif self.builtin_error:
            items.append(dict(id="flux2-klein-4b", backend="stable-diffusion.cpp",
                              status="invalid", error=self.builtin_error, protected=True,
                              weightsPath=str(manifest.builtin_files(APP_ROOT)["diffusionModel"])))
        for identifier, path in self.paths().items():
            details = {}
            try:
                data = read_object(path)
                if check:
                    details = self.config_info(data, path.parent)
                model = manifest.parse(data, path.parent, path)
                if model.id != identifier:
                    raise manifest.bad("Registered manifest id has changed")
                items.append(self.checked_info(model) if check else self.info(model))
            except (OSError, EngineError) as error:
                items.append(dict(id=identifier, backend=None, status="invalid", error=str(error), manifest=str(path),
                                  errorCode=getattr(error, "code", None), **details))
        return items

    def command(self, command, params, task):
        identifier = params.get("id")
        if command == "model.list":
            default = self.default or (self.builtin.id if self.builtin else None)
            return {"models": self.list(flag(params, "check")), "defaultId": default}
        if command == "model.config":
            path = self.paths().get(identifier) if isinstance(identifier, str) else None
            if path is None:
                raise invalid("Only registered models can be edited")
            return {"manifest": read_object(path), "manifestDirectory": str(path.parent)}
        if command == "model.inspect_file":
            path = path_param(params, "input")
            configure = flag(params, "configure")
            if self.builtin and not configure and path == self.builtin.files["diffusionModel"]:
                self.validate(self.builtin, task)
                return {"existingId": self.builtin.id}
            description = weight_files.inspect(path, APP_ROOT)
            if configure and description["backend"] == "onnx":
                return {"manifest": description}
            if description.get("variant"):
                files = description["files"]
                missing = [role for role in ("textEncoder", "vae")
                           if role not in files or not Path(files[role]).is_file()]
                if configure:
                    supported = "--lora-model-dir" in sd_cpp.cli_help(files["executable"])
                    return {"manifest": description, "missingComponents": missing, "supportsAdapters": supported}
                if missing:
                    raise manifest.bad("Missing compatible model components: " + ", ".join(missing))
            self.validate(manifest.parse(description, path.parent), task)
            return {"manifest": description}
        if command in ("model.add", "model.update"):
            path = path_param(params, "manifest")
            model = manifest.from_file(path)
            if self.builtin and model.id == self.builtin.id:
                raise invalid("The local preset id is reserved")
            update = command == "model.update"
            if update and (identifier != model.id or identifier not in self.paths()):
                raise invalid("The updated manifest must match an existing registered model id")
            self.validate(model, task)
            stored_path = os.path.relpath(path, self.registry.parent) if flag(params, "portable") else str(path)
            with self.lock, closing(sqlite3.connect(self.registry)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY, path TEXT NOT NULL)")
                if update:
                    result = db.execute("UPDATE models SET path=? WHERE id=?", (stored_path, identifier))
                    if result.rowcount != 1:
                        raise invalid("The model is no longer registered")
                    if self.loaded and self.loaded.id == identifier:
                        self.close()
                else:
                    try:
                        db.execute("INSERT INTO models VALUES (?,?)", (model.id, stored_path))
                    except sqlite3.IntegrityError as error:
                        raise invalid(f"Model already registered: {model.id}") from error
            return self.info(model)
        if command == "model.remove":
            if not isinstance(identifier, str) or identifier not in self.paths():
                raise invalid("Only registered models can be removed")
            with self.lock:
                if self.loaded and self.loaded.id == identifier:
                    self.close()
                with closing(sqlite3.connect(self.registry)) as db, db:
                    db.execute("DELETE FROM models WHERE id=?", (identifier,))
            return {"id": identifier, "removed": True}
        if identifier == "mock" and command in ("model.info", "model.validate"):
            return mock.MODEL
        model = self.find(identifier)
        if command == "model.info":
            return self.info(model)
        if command == "model.validate":
            self.validate(model, task)
            return dict(self.info(model), validation="tensor_signature" if model.backend == "onnx"
                        else "components_and_cli")
        if model.backend != "onnx":
            raise EngineError("CAPABILITY_MISSING", "sd-cli loads and releases its model per task")
        with self.lock:
            if command == "model.load":
                self.load_onnx(model, task)
                result = self.info(model)
                self.expire()
            else:
                if self.loaded == model:
                    self.close()
                result = self.info(model)
        task.send("model.status", result)
        return result

    def validate(self, model, task):
        if model.backend == "stable-diffusion.cpp":
            sd_cpp.validate_cli(model)
            return
        worker = onnx.Worker()
        try:
            worker.load(model, self.threads, task)
        finally:
            worker.close()

    def load_onnx(self, model, task):
        if model == self.loaded and self.worker.child.poll() is None:
            return None
        self.close()
        task.send("model.status", dict(model.info(), status="loading"))
        worker = onnx.Worker()
        try:
            metadata = worker.load(model, self.threads, task)
        except BaseException:
            worker.close()
            raise
        self.worker, self.loaded, self.loaded_info = worker, model, metadata
        self.expire()
        task.send("model.status", dict(model.info(), status="loaded"))
        return metadata["loadElapsedMs"]

    def expire(self):
        if self.timer:
            self.timer.cancel()
        timer = self.timer = Timer(self.idle_seconds, lambda: self.close(timer))
        timer.daemon = True
        timer.start()

    def close(self, expected=None):
        with self.lock:
            if expected is not None and self.timer is not expected:
                return
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.worker:
                self.worker.close()
                self.worker = self.loaded = self.loaded_info = None

    def ai(self, params, operation):
        if not isinstance(operation, str) or operation not in OPERATIONS:
            raise invalid(f"Unknown AI operation: {operation}")
        if "manifest" in params:
            if "modelId" in params:
                raise invalid("Specify modelId or manifest")
            model = manifest.from_file(path_param(params, "manifest"))
        else:
            model = self.find(params.get("modelId", self.default or (self.builtin.id if self.builtin else None)))
        if not OPERATIONS[operation].intersection(model.capabilities):
            raise EngineError("CAPABILITY_MISSING", f"{model.id} cannot perform {operation}")
        return model

    def generate(self, model, operation, params, source, mask, folder, task):
        opts = params.get("inference", {})
        if not isinstance(opts, dict):
            raise invalid("inference must be an object")
        prompt = params.get("prompt", "")
        preserve_style = flag(params, "preserveOriginalStyle", True)
        if not isinstance(prompt, str) or "\x00" in prompt:
            raise invalid("prompt must be a string")
        w, h = source.shape[1], source.shape[0]
        matte = operation == "remove_background"
        metrics = dict(modelId=model.id, backend=model.backend, operation=operation, sourceResolution=[w, h],
                       promptTokens=None, completionTokens=None, tokensPerSecond=None,
                       currentStep=None, totalSteps=None, stepsPerSecond=None, secondsPerStep=None,
                       inputResolution=None, outputResolution=None, imagesGenerated=1, seed=None,
                       inferenceElapsedMs=None, loadElapsedMs=None)
        with tempfile.TemporaryDirectory(prefix="infer-", dir=folder) as working:
            working = Path(working)
            try:
                if model.backend == "onnx":
                    if opts.keys() - {"width", "height", "device"} or opts.get("device", "cpu") != "cpu" or prompt:
                        raise invalid("ONNX accepts width, height and device=cpu, without a prompt")
                    with self.lock:
                        metrics["loadElapsedMs"] = self.load_onnx(model, task)
                        fixed = self.loaded_info["size"]
                        if any(native > (bound or 4096) for native, bound in zip((w, h), fixed)):
                            raise EngineError("RESOURCE_EXHAUSTED",
                                              "Selection plus context exceeds the ONNX input limit. "
                                              "Reduce the selection or context.")
                        dimensions = [opts.get(key, bound or native)
                                      for key, bound, native in zip(("width", "height"), fixed, (w, h))]
                        if any(type(value) is not int or not 1 <= value <= 4096 or (bound and value != bound)
                               for value, bound in zip(dimensions, fixed)):
                            raise invalid("Requested dimensions do not match the ONNX input signature")
                        if dimensions[0] < w or dimensions[1] < h:
                            raise invalid("The ONNX model cannot fit the source region plus context without resizing")
                        input_file, output_file = working / "input.npy", working / "output.npy"
                        pixels, crop = pad_input(source, dimensions)
                        np.save(input_file, pixels, allow_pickle=False)
                        task.phase("inference", "Running ONNX Runtime")
                        task.progress(None, "Waiting for ONNX Runtime")
                        try:
                            result = self.worker.call("run", task, input=str(input_file), output=str(output_file))
                            generated = np.load(output_file, allow_pickle=False)
                        except BaseException:
                            self.close()
                            raise
                        finally:
                            if self.worker:
                                self.expire()
                        metrics.update(result, inputResolution=dimensions)
                else:
                    if not prompt.strip():
                        raise invalid("A nonempty prompt is required by stable-diffusion.cpp")
                    arguments = sd_cpp.options(model, opts, w, h)
                    dimensions = (arguments["width"], arguments["height"])
                    input_file, output_file = working / "source.png", working / "result.png"
                    prepared, crop = pad_input(source, dimensions)
                    Image.fromarray(np.rint(prepared * 255).astype(np.uint8)).save(input_file)
                    mask_file = None
                    if model.profile == "inpaint":
                        mask_file = working / "mask.png"
                        encoded = np.zeros(prepared.shape[:2], dtype=np.uint8)
                        encoded[crop] = mask.astype(np.uint8)*255
                        Image.fromarray(encoded).save(mask_file)
                    task.send("model.status", dict(model.info(), status="running"))
                    task.phase("inference", "Running stable-diffusion.cpp")
                    task.progress(None, "Waiting for sd-cli")
                    result = sd_cpp.infer(model, input_file, output_file, mask_file, prompt, arguments, task,
                                          preserve_style=preserve_style)
                    with Image.open(output_file) as image:
                        if image.size != dimensions:
                            raise EngineError("BACKEND_FAILED", f"Unexpected GGUF output dimensions: {image.size}")
                        generated = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
                    metrics.update(result, inputResolution=[prepared.shape[1], prepared.shape[0]])
                    task.send("model.status", dict(model.info(), status="ready"))
            except EngineError as error:
                if error.code in ("BACKEND_FAILED", "MODEL_INVALID", "CAPABILITY_MISSING", "RESOURCE_EXHAUSTED"):
                    task.send("model.status", dict(model.info(), status="error", error=error.payload()))
                elif model.backend == "stable-diffusion.cpp" and error.code == "CANCELLED":
                    task.send("model.status", dict(model.info(), status="ready"))
                raise
        metrics["outputResolution"] = [generated.shape[1], generated.shape[0]]
        if metrics["inputResolution"] != metrics["outputResolution"]:
            raise EngineError("BACKEND_FAILED", "Model input and output resolutions differ", metrics)
        task.send("model.metrics", metrics)
        return generated[crop], matte, metrics


def pad_input(source, dimensions):
    height, width = source.shape[:2]
    dw, dh = dimensions[0] - width, dimensions[1] - height
    left, top = dw // 2, dh // 2
    crop = (slice(top, top + height), slice(left, left + width))
    if not (dw or dh):
        return source, crop
    return np.pad(source, ((top, dh - top), (left, dw - left), (0, 0)), mode="edge"), crop
