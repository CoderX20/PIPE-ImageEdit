"""Emit hardware samples during tasks or throughout a server session."""

from threading import Condition, Thread

from pipe_engine.core.errors import invalid
from pipe_engine.imaging.region import integer
from pipe_engine.protocol.events import event
from pipe_engine.telemetry.metrics import METRICS, Sampler


def configuration(params):
    mode = params.get("mode", "off")
    interval = integer(params.get("intervalMs", 1000), "intervalMs", 500)
    metrics = params.get("metrics", list(METRICS))
    if (mode not in ("off", "task", "always") or interval > 10000
            or not isinstance(metrics, list) or any(item not in METRICS for item in metrics)):
        raise invalid("Invalid telemetry mode, interval or metrics")
    return dict(mode=mode, intervalMs=interval, metrics=list(dict.fromkeys(metrics)))


class Telemetry:
    def __init__(self, workspace, settings, emit):
        self.sampler = Sampler(workspace)
        self.settings = settings
        self.emit = emit
        self.condition = Condition()
        self.active = None
        self.stopped = False
        self.generation = 0
        self.thread = Thread(target=self.run)
        self.thread.start()

    def configure(self, params):
        with self.condition:
            self.settings = configuration(dict(self.settings, **params))
            self.generation += 1
            self.condition.notify_all()
            return self.settings

    def task(self, value):
        with self.condition:
            self.active = value
            if self.settings["mode"] == "task":
                self.generation += 1
                self.condition.notify_all()

    def run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.stopped or self.settings["mode"] == "always"
                                        or (self.settings["mode"] == "task" and self.active is not None))
                if self.stopped:
                    return
                settings, task, generation = self.settings, self.active, self.generation
            try:
                data = self.sampler.sample(settings["metrics"])
            except (ValueError, OSError, RuntimeError):
                data = None
            with self.condition:
                if data is not None and generation == self.generation and not self.stopped:
                    if task and settings["mode"] == "task":
                        task.send("hardware.metrics", data)
                    else:
                        self.emit(event("hardware.metrics", data))
                self.condition.wait_for(lambda: self.stopped or generation != self.generation,
                                        timeout=settings["intervalMs"]/1000)

    def close(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()
        self.thread.join()
        self.sampler.close()
