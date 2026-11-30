"""Route the same operations from CLI and JSONL."""

from pathlib import Path
import shutil
from uuid import uuid4

from pipe_engine import __version__
from pipe_engine.algorithms.registry import TOOLS, describe
from pipe_engine.core.cache import Cache
from pipe_engine.core.errors import invalid
from pipe_engine.core.paths import workspace_path
from pipe_engine.core.session import Session
from pipe_engine.core.task import Task
from pipe_engine.imaging import io
from pipe_engine.imaging.region import integer
from pipe_engine.inference.backends import mock
from pipe_engine.inference.manager import Models, OPERATIONS
from pipe_engine.protocol.request import VERSION
from pipe_engine.telemetry.metrics import Sampler

SIMPLE = ("engine.info", "engine.capabilities", "engine.health", "image.info", "edit.list",
          "edit.describe", "backend.list", "backend.info", "backend.validate", "model.list",
          "model.info", "model.config", "model.validate", "model.inspect_file", "model.add", "model.update",
          "model.remove", "ai.list", "ai.describe",
          "hardware.info", "cache.info", "cache.clean")
LONG = ("image.open", "image.convert", "image.preview", "image.tile", "image.save", "image.save_as",
        "edit.run", "ai.run")
SESSION = ("image.close", "image.retain",
           "session.list", "session.recover", "model.load", "model.unload")
CONTROL = ("task.status", "task.cancel", "task.terminate", "engine.shutdown", "telemetry.configure",
           "engine.processes", "engine.heartbeat")
CLI = tuple(command for command in SIMPLE + LONG
            if command not in ("image.open", "image.save", "image.save_as")) + ("hardware.monitor",)


class Dispatcher:
    def __init__(self, workspace, options, serve=False):
        parent = workspace_path(workspace)
        self.root = parent / f"engine-{uuid4().hex}"
        self.root.mkdir(parents=True)
        self.cache = Cache(self.root, options["recovery"])
        self.startup_cleanup = self.cache.clean({"dryRun": False})
        self.options = options
        self.serve = serve
        self.models = Models(parent / "model-registry.sqlite", options)
        self.sessions = {}
        self.keep = False

    def close(self, recover=False):
        self.models.close()
        for session in self.sessions.values():
            if recover and self.options["recovery"] and session.snapshots.state()["dirty"]:
                try:
                    session.pause_warm()
                    session.close_display()
                    session.snapshots.db.close()
                    self.cache.preserve(session.root)
                except OSError:
                    # Preserve the leased directory for the next startup scan to retry.
                    self.cache.lease.close()
                    raise
            else:
                session.close()
        self.sessions.clear()
        self.cache.close(self.keep)

    def session(self, request):
        session = self.sessions.get(request.session)
        if session is None:
            raise invalid("Unknown or missing sessionId")
        return session

    def run(self, request, task=None):
        command, p = request.command, request.params
        if command == "engine.info":
            return dict(version=__version__, protocolVersion=VERSION, offline=self.options["offline"])
        if command == "engine.health":
            return {"status": "ok"}
        if command == "engine.capabilities":
            return dict(commands=list(SIMPLE + LONG + SESSION + CONTROL),
                        operations=list(TOOLS), formats=list(io.FORMATS), backends=self.models.backends())
        if command == "image.info":
            if request.session is not None:
                session = self.session(request)
                return session.state(session.version(request.base).id)
            with io.vips_errors():
                _, meta, _ = io.load(io.path_param(p, "input"), p.get("page", 0))
            return io.public_info(meta)
        if command == "edit.list":
            return {"operations": list(TOOLS)}
        if command == "edit.describe":
            return describe(p.get("operation"))
        if command.startswith("model.") and command in SIMPLE + SESSION:
            return self.models.command(command, p, task or Task(request, lambda _: None))
        if command.startswith("backend.") and command in SIMPLE:
            backends = self.models.backends()
            if command == "backend.list":
                return {"backends": backends}
            info = next((item for item in backends if item["id"] == p.get("id", "mock")), None)
            if info is None:
                raise invalid("Unknown backend")
            if command == "backend.validate":
                self.models.validate_backend(info["id"])
                return dict(info, validated=True)
            return info
        if command in ("ai.list", "ai.describe"):
            models = self.models.list()
            enabled = {name: [model["id"] for model in models if caps.intersection(model.get("capabilities", []))]
                       for name, caps in OPERATIONS.items()}
            enabled["simulate"] = ["mock"]
            if command == "ai.list":
                return {"operations": [name for name, ids in enabled.items() if ids], "models": enabled}
            name = p.get("operation", "simulate")
            if not isinstance(name, str) or name not in enabled:
                raise invalid("Unknown AI operation")
            if name == "simulate":
                return dict(operation=name, backend="mock", simulated=True,
                            inference={"steps": 4, "delayMs": 20, "fail": False})
            return dict(operation=name, models=enabled[name], available=bool(enabled[name]),
                        requiredCapabilities=sorted(OPERATIONS[name]))
        if command == "hardware.info":
            sampler = Sampler(self.root)
            try:
                return sampler.sample()
            finally:
                sampler.close()
        if command == "cache.info":
            return self.cache.info()
        if command == "cache.clean":
            result = self.cache.clean(p)
            if p.get("scope") == "session":
                sessions = [self.session(request)] if request.session else self.sessions.values()
                for session in sessions:
                    eligible, reclaimed, failures = self.cache.clean_session(session, result["dryRun"])
                    result["eligibleBytes"] += eligible
                    result["reclaimedBytes"] += reclaimed
                    result["skippedBytes"] = max(0, result["skippedBytes"] - reclaimed)
                    result["failures"].extend(failures)
            if self.serve:
                task.send("cache.cleaned", result)
            return result
        if command == "ai.run":
            if p.get("operation", "simulate") == "simulate":
                opts = p.get("inference", {})
                if isinstance(opts, dict) and opts.get("unresponsive") is True:
                    from pipe_engine.core.native_worker import run
                    if opts.keys() - {"unresponsive"}:
                        raise invalid("Unresponsive simulation takes no additional inference options")
                    task.phase("inference", "Starting unresponsive mock worker")
                    return run(task, self.root, "unresponsive", cooperative=False, seconds=45)
                return mock.infer(p, task)
            model = self.models.ai(p, p["operation"])
            if request.session is not None:
                session = self.session(request)
                return session.ai_edit(self.models, model, p, request.base, task)
            session = Session(self.root, self.options)
            try:
                session.open(p, task, final=False)
                result = session.ai_edit(self.models, model, p, None, task, require=False)
                return dict(session.save(p, task, expected=result["version"]), inference=result["inference"])
            finally:
                session.close()
        if command == "session.list":
            return {"sessions": [session.state() for session in self.sessions.values()],
                    "recoveries": self.cache.recoveries()}
        if command == "session.recover":
            identifier = p.get("recoveryId")
            destination = self.root / f"session-{uuid4().hex}"
            self.cache.claim(identifier, destination)
            try:
                session = Session(self.root, self.options, restored=destination)
                result = session.state()
            except Exception:
                destination.replace(self.cache.parent / f"recovery-{identifier}")
                raise
            self.sessions[session.id] = session
            return result
        if command == "image.open":
            session = Session(self.root, self.options, task.session)
            try:
                result = session.open(p, task)
            except Exception:
                session.close()
                raise
            self.sessions[session.id] = session
            return result
        if request.session is None and command in ("image.convert", "image.preview", "image.tile", "edit.run"):
            return self.file_command(command, p, task)
        if command in ("image.close", "image.save", "image.save_as", "image.preview", "image.tile",
                       "edit.run", "image.retain"):
            return self.session_command(request, task)
        raise invalid(f"Unknown command: {command}")

    def display(self, command, session, p, expected, task):
        version = session.version(expected)
        task.phase("display", "Generating display image")
        if command == "image.tile":
            return session.display(task, version, "tile", parameters=p)
        width = integer(p.get("maxWidth", 1024), "maxWidth", 1)
        height = integer(p.get("maxHeight", 1024), "maxHeight", 1)
        if max(width, height) > 4096:
            raise invalid("Preview dimensions must be <= 4096")
        if (width, height) == (1024, 1024) and session.preview and session.preview["version"] == version.id:
            return session.preview
        return session.display(task, version, "display_preview", width=width, height=height)

    def file_command(self, command, p, task):
        session = Session(self.root, self.options)
        keep = None
        try:
            if command == "image.preview":
                source = io.path_param(p, "input")
                width = integer(p.get("maxWidth", 1024), "maxWidth", 1)
                height = integer(p.get("maxHeight", 1024), "maxHeight", 1)
                if max(width, height) > 4096:
                    raise invalid("Preview dimensions must be <= 4096")
                task.phase("preview", "Generating source preview")
                fingerprint = io.signature(source)
                result = session.native(task, "preview", source=str(source), page=p.get("page", 0),
                                        pyramid=str(session.pyramid.root), width=width, height=height)
                io.check_source(source, fingerprint)
                result["version"] = None
            else:
                session.open(p, task, final=False)
                if command == "image.tile":
                    result = self.display(command, session, p, None, task)
            if command in ("image.preview", "image.tile"):
                if not self.serve:
                    keep = Path(result["path"])
                    self.keep = True
                else:
                    display = self.root / f"{task.id}.png"
                    shutil.copyfile(result["path"], display)
                    result["path"] = str(display)
                return result
            selected = session.edit(p, None, task, require=False)["version"] if command == "edit.run" else None
            return session.save(p, task, expected=selected)
        finally:
            session.close(keep)

    def session_command(self, request, task):
        session = self.session(request)
        command, p = request.command, request.params
        if command == "image.close":
            session.close()
            del self.sessions[session.id]
            return {"sessionId": session.id}
        if command in ("image.preview", "image.tile"):
            return self.display(command, session, p, request.base, task)
        if command in ("image.save", "image.save_as"):
            return session.save(p, task, save_as=command == "image.save_as", expected=request.base)
        if command == "edit.run":
            return session.edit(p, request.base, task)
        return session.retain(request.base, p.get("retainVersions", []))
