"""Reference Windows GUI and the JSONL client used by it."""

import json
import os
from queue import Queue
import subprocess
from threading import Event, Lock, Thread
from uuid import uuid4

import psutil

from pipe_engine.core.processes import ProcessTree, worker_command


class ManagedClient:
    def __init__(self, workspace=None, executable=None):
        if os.name != "nt":
            raise RuntimeError("The managed reference client requires Windows")
        name = "Local\\PIPE-" + uuid4().hex
        args = [executable, "serve"] if executable else worker_command("serve")
        args += ["--owner-pid", str(os.getpid()), "--owner-created", str(psutil.Process().create_time()),
                 "--owner-job", name, "--heartbeat"]
        if workspace:
            args += ["--workspace", str(workspace)]
        self.tree = ProcessTree(args, name=name, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.child = self.tree.child
        self.messages = Queue()
        self.lock = Lock()
        self.stopped = Event()
        self.reader = Thread(target=self.read, daemon=True)
        self.reader.start()
        self.watchdog = Thread(target=self.heartbeat, daemon=True)
        self.watchdog.start()

    def read(self):
        try:
            for line in self.child.stdout:
                message = json.loads(line)
                if not str(message.get("requestId", "")).startswith("heartbeat-"):
                    self.messages.put(message)
        finally:
            self.messages.put(None)

    def send(self, command, params=None, request_id=None, **context):
        request_id = request_id or uuid4().hex
        request = dict(protocolVersion="1.0", requestId=request_id, command=command,
                       parameters=params or {}, **context)
        with self.lock:
            self.child.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
            self.child.stdin.flush()
        return request_id

    def heartbeat(self):
        while not self.stopped.wait(2):
            try:
                self.send("engine.heartbeat", request_id="heartbeat-" + uuid4().hex)
            except (OSError, ValueError):
                return

    def stop(self, force=False):
        self.stopped.set()
        if force:
            self.tree.terminate()
        else:
            try:
                self.send("engine.shutdown")
            except (OSError, ValueError):
                self.tree.terminate()

    def close(self):
        self.tree.finish()
        self.reader.join(5)
        self.watchdog.join(3)
        self.child.stdin.close()
        self.child.stdout.close()


def launch():
    from pathlib import Path
    import sys

    folder = Path(sys.executable).parent if getattr(sys, 'frozen', False) else (
        Path(__file__).resolve().parents[1] / 'dist' / 'PIPE')
    program = folder / 'PIPE-GUI.exe'
    if not program.is_file():
        print('Build the Windows package first (build/build-windows.ps1).', file=sys.stderr)
        return 3
    return subprocess.call([str(program)])
