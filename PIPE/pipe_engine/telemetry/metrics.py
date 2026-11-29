"""Read OS and GPU counters and compute rates over monotonic intervals."""

import os
import shutil
from time import monotonic

import psutil

from pipe_engine.telemetry.providers.nvidia import Nvidia

METRICS = ("cpu", "memory", "gpu", "vram", "disk", "process", "workspace")


class Sampler:
    def __init__(self, workspace):
        self.workspace = workspace
        self.nvidia = None
        self.previous = None
        self.processes = {}
        self.cpu = psutil.cpu_times()

    def sample(self, metrics=METRICS):
        result = {}
        if "cpu" in metrics:
            current = psutil.cpu_times()
            total = sum(getattr(current, field) - getattr(self.cpu, field)
                        for field in current._fields if field not in ("guest", "guest_nice"))
            idle = (current.idle - self.cpu.idle) + (getattr(current, "iowait", 0) - getattr(self.cpu, "iowait", 0))
            percent = round(max(0, min(100, (total-idle)/total*100)), 2) if total > 0 else None
            result["cpu"] = dict(usagePercent=percent, logicalCores=psutil.cpu_count())
            self.cpu = current
        if "memory" in metrics:
            memory = psutil.virtual_memory()
            result["memory"] = dict(totalBytes=memory.total, usedBytes=memory.total-memory.available,
                                    availableBytes=memory.available)
        if "gpu" in metrics or "vram" in metrics:
            if self.nvidia is None:
                self.nvidia = Nvidia()
            result["gpus"] = self.nvidia.read()
        if "process" in metrics:
            parent = psutil.Process()
            try:
                current = [parent, *parent.children(recursive=True)]
            except psutil.Error:
                current = [parent]
            rows, live = [], {}
            for process in current:
                try:
                    identity = (process.pid, process.create_time())
                    known = self.processes.get(identity)
                    active = known or process
                    measured = active.cpu_percent()
                    rows.append(dict(pid=active.pid, cpuPercent=measured if known else None,
                                     rssBytes=active.memory_info().rss))
                    live[identity] = active
                except psutil.Error:
                    continue
            self.processes = live
            parent_row = next((row for row in rows if row["pid"] == parent.pid), {"pid": parent.pid})
            result["process"] = dict(parent_row, cpuPercentScale="oneLogicalCore",
                                     children=[row for row in rows if row["pid"] != parent.pid])
        if "disk" in metrics:
            current, now = psutil.disk_io_counters(), monotonic()
            rates = dict(readBytesPerSecond=None, writeBytesPerSecond=None)
            if current and self.previous:
                last, at = self.previous
                for name in ("read", "write"):
                    delta = getattr(current, name+"_bytes") - getattr(last, name+"_bytes")
                    if now > at and delta >= 0:
                        rates[name+"BytesPerSecond"] = round(delta/(now-at))
            self.previous = (current, now) if current else None
            result["disk"] = rates
        if "workspace" in metrics:
            used = 0
            for folder, _, names in os.walk(self.workspace):
                for name in names:
                    try:
                        used += os.stat(os.path.join(folder, name)).st_size
                    except OSError:
                        continue
            result["workspace"] = dict(usedBytes=used, freeBytes=shutil.disk_usage(self.workspace).free)
        return result

    def close(self):
        if self.nvidia:
            self.nvidia.close()
