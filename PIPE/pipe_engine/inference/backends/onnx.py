"""Control a persistent, isolated CPU ONNX session."""

import importlib.util
import json
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread

from pipe_engine.core.errors import EngineError
from pipe_engine.core.processes import ProcessTree, worker_command


def available():
    return importlib.util.find_spec("onnxruntime") is not None


def validate():
    if not available():
        raise EngineError("CAPABILITY_MISSING", "ONNX Runtime is unavailable")
    try:
        probe = subprocess.run(worker_command("__onnx_probe"), capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise EngineError("BACKEND_FAILED", f"Could not probe ONNX Runtime: {error}") from error
    if probe.returncode or probe.stdout.strip() != b"True":
        raise EngineError("BACKEND_FAILED", "ONNX Runtime CPU execution provider is unavailable")


class Worker:
    def __init__(self):
        if not available():
            raise EngineError("CAPABILITY_MISSING", "ONNX Runtime is unavailable")
        self.tree = ProcessTree(worker_command("__onnx_worker"), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.child = self.tree.child
        self.messages = Queue()

        def receive():
            for line in self.child.stdout:
                self.messages.put(line)
            self.messages.put(None)

        self.reader = Thread(target=receive)
        self.reader.start()

    def call(self, command, task=None, **params):
        if task:
            task.attach(self.tree, "onnx-worker")
        try:
            self.child.stdin.write((json.dumps(dict(command=command, **params)) + "\n").encode())
            self.child.stdin.flush()
            while True:
                if task:
                    task.guard()
                try:
                    line = self.messages.get(timeout=0.1)
                    break
                except Empty:
                    continue
            if line is None:
                raise OSError("ONNX worker exited")
            message = json.loads(line)
        except (OSError, ValueError) as error:
            if task:
                task.check()
            raise EngineError("BACKEND_FAILED", str(error)) from error
        finally:
            if task:
                task.detach(self.tree)
        if "error" in message:
            raise EngineError("MODEL_INVALID" if command == "load" else "BACKEND_FAILED", message["error"])
        return message["result"]

    def close(self):
        self.tree.finish()
        self.reader.join()
        self.child.stdin.close()
        self.child.stdout.close()

    def load(self, model, threads, task):
        return self.call("load", task, model=str(model.files["model"]),
                         layout=model.options.get("layout", "NCHW"),
                         channels=3 if model.profile == "rgb" else 1, threads=threads)
