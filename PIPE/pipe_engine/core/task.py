"""Task lifecycle and a cooperative cancellation boundary for commits."""

from contextlib import contextmanager
from threading import Event, Lock
from time import monotonic
from uuid import uuid4

import psutil

from pipe_engine.core.errors import EngineError, classify
from pipe_engine.protocol.events import event


class Task:
    def __init__(self, request, emit, session=None, log_level="info"):
        self.id = uuid4().hex
        self.request = request
        self.session = session or request.session
        self.emit = emit
        self.log_level = log_level
        self.cancelled = Event()
        self.lock = Lock()
        self.committed = False
        self.status = "queued"
        self.started = self.phase_started = monotonic()
        self.phase_name = "queued"
        self.worker = None
        self.role = None
        self.forced = False
        self.timeout = None
        self.memory_limit = 0

    def snapshot(self):
        return dict(taskId=self.id, sessionId=self.session, status=self.status, phase=self.phase_name)

    def cancel(self):
        with self.lock:
            accepted = self.status in ("queued", "running") and not self.committed
            if accepted:
                self.cancelled.set()
            return dict(self.snapshot(), accepted=accepted)

    def terminate(self):
        with self.lock:
            accepted = self.status in ("queued", "running") and not self.committed
            if accepted:
                if not self.forced:
                    self.send("task.terminating", self.snapshot())
                self.forced = True
                self.cancelled.set()
                if self.worker is not None:
                    self.worker.terminate()
            return dict(self.snapshot(), accepted=accepted)

    def attach(self, worker, role):
        with self.lock:
            self.worker, self.role = worker, role
            if self.forced:
                worker.terminate()

    def detach(self, worker):
        with self.lock:
            if self.worker is worker:
                self.worker = self.role = None

    def check_deadline(self):
        if self.timeout is not None and monotonic() >= self.timeout and not self.committed:
            raise EngineError("TIMEOUT", "Task deadline exceeded")

    def check(self):
        self.check_deadline()
        if self.cancelled.is_set() and not self.committed:
            raise EngineError("CANCELLED", "Task terminated" if self.forced else "Task cancelled",
                              {"forced": self.forced})

    def guard(self):
        self.check()
        tree = self.worker
        if not self.memory_limit or tree is None:
            return
        try:
            root = psutil.Process(tree.child.pid)
            processes = [root, *root.children(recursive=True)]
            rss = 0
            for process in processes:
                try:
                    rss += process.memory_info().rss
                except psutil.NoSuchProcess:
                    continue
        except psutil.Error:
            return
        if rss > self.memory_limit:
            raise EngineError("RESOURCE_EXHAUSTED", "Worker memory budget exceeded",
                              {"rssBytes": rss, "limitBytes": self.memory_limit})

    @contextmanager
    def commit(self, final=True):
        with self.lock:
            self.check()
            yield
            self.committed = final

    def send(self, name, data):
        self.emit(event(name, data, requestId=self.request.id, taskId=self.id, sessionId=self.session))

    def elapsed(self):
        now = monotonic()
        return dict(elapsedMs=round((now - self.started) * 1000),
                    phaseElapsedMs=round((now - self.phase_started) * 1000))

    def phase(self, phase, message):
        self.phase_name, self.phase_started = phase, monotonic()
        self.send("task.phase", dict(phase=phase, message=message, **self.elapsed()))
        if self.log_level in ("debug", "info"):
            params = self.request.params
            self.send("task.log", dict(operation=params.get("operation", self.request.command),
                                       phase=phase, message=message,
                                       path=params.get("input", params.get("output")), **self.elapsed()))

    def progress(self, value, message):
        self.send("task.progress", dict(phase=self.phase_name, progress=value, message=message,
                                        **self.elapsed()))

    def run(self, execute):
        self.status = "running"
        self.started = self.phase_started = monotonic()
        self.send("task.started", {"command": self.request.command})
        try:
            timeout = self.request.params.get("timeoutMs")
            from pipe_engine.imaging.region import integer
            if timeout is not None:
                self.timeout = self.started + integer(timeout, "timeoutMs", 1) / 1000
            limit = self.request.params.get("memoryLimitMB")
            if limit is not None:
                limit = integer(limit, "memoryLimitMB", 1) << 20
                self.memory_limit = min(limit, self.memory_limit) if self.memory_limit else limit
            self.check()
            result = execute(self.request, self)
            self.check()
        except Exception as caught:
            failure = classify(caught)
            if failure.code in ("RESOURCE_EXHAUSTED", "DISK_FULL"):
                self.send("resource.warning", failure.payload())
            self.status = "cancelled" if failure.code == "CANCELLED" else "failed"
            self.send("task." + self.status, dict(error=failure.payload(), **self.elapsed()))
            return None, failure
        self.status = "completed"
        self.send("task.completed", dict(result, **self.elapsed()))
        return result, None
