"""Isolate native image operations while the supervisor owns all commits."""

from contextlib import contextmanager
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import sys
from threading import Thread
from uuid import uuid4

from pipe_engine.core.errors import EngineError, classify
from pipe_engine.core.processes import ProcessTree, worker_command


class DisplayWorker:
    def __init__(self):
        self.tree = ProcessTree(worker_command("__display_worker"), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.acks = Queue()

        def read():
            for line in self.tree.child.stdout:
                self.acks.put(line)
            self.acks.put(None)

        self.thread = Thread(target=read)
        self.thread.start()

    def submit(self, request, output, task):
        child = self.tree.child
        task.attach(self.tree, "display-worker")
        try:
            child.stdin.write((json.dumps([str(request), str(output)]) + "\n").encode())
            child.stdin.flush()
            while True:
                task.guard()
                try:
                    reply = self.acks.get(timeout=0.075)
                except Empty:
                    continue
                if reply != b"ok\n":
                    raise EngineError("IO_ERROR", "Display worker exited unexpectedly")
                return
        finally:
            task.detach(self.tree)

    def close(self):
        if self.tree.child.stdin.closed:
            return
        self.tree.finish()
        self.thread.join()
        self.tree.child.stdin.close()
        self.tree.child.stdout.close()


@contextmanager
def task_folder(root):
    folder = root / f"work-{uuid4().hex[:12]}"
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


def run(task, root, operation, cooperative=True, display=None, **values):
    with task_folder(root) as folder:
        request = folder / "request.json"
        output = folder / "result.json"
        request.write_text(json.dumps(dict(operation=operation, **values), ensure_ascii=False), encoding="utf-8")
        diagnostics = folder / "stderr.log"
        if display:
            try:
                display.submit(request, output, task)
                return result_from(output)
            except BaseException:
                display.close()
                raise
        with diagnostics.open("wb") as log:
            tree = ProcessTree(worker_command("__native_worker", request, output),
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
            task.attach(tree, "image-worker")
            try:
                while tree.child.poll() is None:
                    if cooperative:
                        task.cancelled.wait(0.075)
                        task.guard()
                    else:
                        from time import sleep
                        sleep(0.075)
                        task.check_deadline()
                task.check()
                if tree.child.returncode or not output.exists():
                    raise EngineError("IO_ERROR", f"Native worker exited with code {tree.child.returncode}")
                return result_from(output)
            finally:
                tree.finish()
                task.detach(tree)


def result_from(output):
    result = json.loads(output.read_text(encoding="utf-8"))
    if "error" in result:
        error = result["error"]
        raise EngineError(error["code"], error["message"], error["details"], error["retryable"])
    return result["result"]


class Context:
    def check(self):
        pass

    def progress(self, *args):
        pass

    def phase(self, *args):
        pass


def execute(values):
    if values["operation"] == "unresponsive":
        from time import sleep
        from pipe_engine.core.processes import worker_command
        # The simulated descendant inherits the task's Job.
        child = subprocess.Popen(worker_command("__mock_sleep", values["seconds"]),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sleep(values["seconds"])
        child.wait()
        return {"simulated": True}
    from pipe_engine.algorithms.registry import execute as edit
    from pipe_engine.algorithms.color_matching import capture
    from pipe_engine.imaging.snapshot import Version
    from pipe_engine.imaging import compositor, io
    from pipe_engine.imaging.pyramid import Pyramid
    from pipe_engine.imaging.region import parse_region
    from pipe_engine.imaging.storage import BlockStore
    import numpy as np

    action = values["operation"]
    task = Context()
    store = BlockStore(Path(values["blocks"]), values["tile"], values["budget"], values["cache"],
                       existing=True)
    if action in ("import", "preview"):
        path = Path(values["source"])
        with io.vips_errors():
            image, meta, fingerprint = io.load(path, values["page"])
            if action == "preview":
                pyramid = Pyramid(Path(values["pyramid"]), store, existing=True)
                result = pyramid.first_preview(image, meta, path, values["width"], values["height"])
            else:
                if meta["estimatedDecodedBytes"] > shutil.disk_usage(store.root).free:
                    raise EngineError("DISK_FULL", "Insufficient disk space for decoded image")
                result = dict(meta=meta, blocks=io.import_blocks(image, meta, store, set(), task),
                              fingerprint=fingerprint)
            io.check_source(path, fingerprint)
        return result
    source = Version(**values["version"])
    if action in ("display_preview", "tile", "warm"):
        from pipe_engine.imaging.pyramid import dimensions
        from pipe_engine.imaging.tiles import tile
        pyramid = Pyramid(Path(values["pyramid"]), store, existing=True)
        if action == "tile":
            return tile(pyramid, source, values["parameters"], task)
        if action == "display_preview":
            return pyramid.preview(source, values["width"], values["height"], task)
        maximum = (max(source.meta["width"], source.meta["height"])-1).bit_length()
        for level in range(1, maximum+1):
            width, height = dimensions(source.meta, level)
            for row, col in store.cells((0, 0, width, height)):
                pyramid.build(source, level, col, row, task)
        return {}
    if action == "encode":
        with io.vips_errors():
            return io.encode_pending(source, store, Path(values["raw"]), Path(values["pending"]),
                                     values["format"], values["parameters"], task)
    region = parse_region(values["region"], source.meta["width"], source.meta["height"])
    if action == "edit":
        meta, blocks = edit(values["tool"], source, region, values["parameters"], store, set(), task,
                            values.get("reference"))
    elif action == "composite":
        with np.load(values["payload"], allow_pickle=False) as payload:
            authorized = payload["mask"]
            original = payload["source"]
            coverage = []
            whole_image = (tuple(values["box"]) == (0, 0, source.meta["width"], source.meta["height"])
                           and authorized.all())
            target = compositor.map_result(payload["generated"], original, authorized,
                                           values["alignment"], values["color_match"], values["matte"],
                                           whole_image=whole_image, capture=coverage.append)
            meta, blocks = compositor.apply(source, store, region, values["box"], authorized, target,
                                            values["feather"], values["matte"], set(), task)
            reference = values.get("reference_output")
            if reference and not whole_image and not values["matte"] and not values["color_match"]:
                alpha = store.read(source, values["box"])[..., -1] if source.meta["alpha"] else None
                samples = capture(original, target, authorized, coverage[0], alpha)
                if samples is not None and sum(array.nbytes for array in samples.values()) + 2048 <= store.budget - store.used:
                    try:
                        np.savez(reference, **samples)
                    except OSError:
                        Path(reference).unlink(missing_ok=True)
    else:
        raise ValueError(f"Unknown worker operation: {action}")
    return dict(meta=meta, blocks=blocks)


def main(request, output):
    try:
        result = {"result": execute(json.loads(Path(request).read_text(encoding="utf-8")))}
    except Exception as error:
        result = {"error": classify(error).payload()}
    Path(output).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0


def display_main():
    for line in sys.stdin.buffer:
        main(*json.loads(line))
        sys.stdout.buffer.write(b"ok\n")
        sys.stdout.buffer.flush()
