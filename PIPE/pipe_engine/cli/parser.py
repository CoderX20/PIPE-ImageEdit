"""CLI for single-run commands and the persistent STDIO engine."""

import argparse
import os
from pathlib import Path
import sys

from pipe_engine import __version__
from pipe_engine.cli.commands import monitor, output, run
from pipe_engine.cli.server import serve
from pipe_engine.core.config import read_object, settings
from pipe_engine.core.dispatcher import CLI, Dispatcher
from pipe_engine.core.errors import classify, exit_code, invalid
from pipe_engine.core.paths import workspace_path
from pipe_engine.core.processes import verify_owner
from pipe_engine.protocol.response import response
from pipe_engine.telemetry.service import configuration


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise invalid(message)


def global_options(parser):
    parser.add_argument("--config")
    parser.add_argument("--workspace")
    parser.add_argument("--output-format", choices=("text", "json", "jsonl"))
    parser.add_argument("--threads", type=int)
    parser.add_argument("--log-level", choices=("debug", "info", "warning", "error"))
    parser.add_argument("--offline", choices=("true", "false"))
    parser.add_argument("--memory-limit-mb", type=int)


def command_parser():
    common = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    global_options(common)
    parser = Parser(prog="PIPE", description="Local image processing engine.", parents=[common])
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    groups = parser.add_subparsers(dest="group")
    server = groups.add_parser("serve", parents=[common], argument_default=argparse.SUPPRESS)
    server.add_argument("--transport", choices=("stdio",), default="stdio")
    server.add_argument("--telemetry", choices=("off", "task", "always"))
    server.add_argument("--telemetry-interval", dest="intervalMs", type=int)
    server.add_argument("--owner-pid", type=int)
    server.add_argument("--owner-created", type=float)
    server.add_argument("--owner-job")
    server.add_argument("--heartbeat", action="store_true")
    children = {}
    for command in CLI:
        group, name = command.split(".")
        if group not in children:
            root = groups.add_parser(group, parents=[common], argument_default=argparse.SUPPRESS)
            children[group] = root.add_subparsers(dest="action", required=True)
        leaf = children[group].add_parser(name, parents=[common], argument_default=argparse.SUPPRESS)
        if command == "model.inspect_file":
            leaf.add_argument("--input")
            leaf.add_argument("--configure", action="store_true")
        if group == "image" or command in ("edit.run", "ai.run"):
            leaf.add_argument("--input")
            leaf.add_argument("--page", type=int)
        if command in ("image.convert", "edit.run", "ai.run"):
            leaf.add_argument("--output")
            leaf.add_argument("--format")
            leaf.add_argument("--quality", type=int)
            leaf.add_argument("--compression")
            leaf.add_argument("--overwrite", action=argparse.BooleanOptionalAction)
            leaf.add_argument("--preserve-metadata", dest="preserveMetadata",
                              action=argparse.BooleanOptionalAction)
        if command.endswith(".run"):
            leaf.add_argument("--request")
        if command in ("edit.describe", "edit.run", "ai.describe", "ai.run"):
            leaf.add_argument("--operation")
        if command == "model.list":
            leaf.add_argument("--check", action="store_true")
        if command in ("backend.info", "backend.validate", "model.info", "model.config",
                       "model.validate", "model.update", "model.remove"):
            leaf.add_argument("--id")
        if command in ("model.add", "model.update", "ai.run"):
            leaf.add_argument("--manifest")
        if command in ("model.add", "model.update"):
            leaf.add_argument("--portable", action="store_true")
        if command == "ai.run":
            leaf.add_argument("--model-id", dest="modelId")
            leaf.add_argument("--prompt")
            leaf.add_argument("--preserve-original-style", dest="preserveOriginalStyle",
                              action=argparse.BooleanOptionalAction)
            leaf.add_argument("--enable-feather", dest="enableFeather", action=argparse.BooleanOptionalAction)
        if command == "hardware.monitor":
            leaf.add_argument("--telemetry-interval", dest="intervalMs", type=int)
        if command == "cache.clean":
            leaf.add_argument("--scope", choices=("unused", "session", "recovery"))
            leaf.add_argument("--dry-run", dest="dryRun", choices=("true", "false"))
            leaf.add_argument("--confirm-discard", dest="confirmDiscard", choices=("true", "false"))
        if command == "image.preview":
            leaf.add_argument("--max-width", dest="maxWidth", type=int)
            leaf.add_argument("--max-height", dest="maxHeight", type=int)
        if command == "image.tile":
            for key in ("level", "col", "row", "x", "y"):
                leaf.add_argument("--" + key, type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = command_parser()
    argv = sys.argv[1:] if argv is None else argv
    mode = "jsonl" if "serve" in argv else "text"
    for index, arg in enumerate(argv):
        if arg.startswith("--output-format="):
            mode = arg.partition("=")[2]
        elif arg == "--output-format" and index + 1 < len(argv):
            mode = argv[index + 1]
    if mode == "json" or mode == "text":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    temp_environment = {}
    try:
        args = vars(parser.parse_args(argv))
        group = args.pop("group")
        if group is None:
            parser.print_help()
            return 0
        mode = "jsonl" if group == "serve" else args.pop("output_format", "text")
        profile = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PIPE" / "config.json"
        options = settings(args.pop("config", profile if profile.is_file() else None))
        workspace = args.pop("workspace", None)
        threads = args.pop("threads", options["threads"])
        if threads < 0:
            raise invalid("threads must be >= 0")
        if threads:
            import cv2
            cv2.setNumThreads(threads)
        options["threads"] = threads
        if "memory_limit_mb" in args:
            limit = args.pop("memory_limit_mb")
            if limit < 0:
                raise invalid("memory-limit-mb must be nonnegative")
            options["memory_limit"] = limit << 20
        options["log_level"] = args.pop("log_level", options["log_level"])
        if "offline" in args:
            options["offline"] = args.pop("offline") == "true"
        temporary = workspace_path(workspace) / "tmp"
        temporary.mkdir(parents=True, exist_ok=True)
        for key in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR"):
            temp_environment[key] = os.environ.get(key)
            os.environ[key] = str(temporary)
        if group == "serve":
            owner = None
            if any(key in args for key in ("owner_pid", "owner_created", "owner_job")):
                if not all(key in args for key in ("owner_pid", "owner_created", "owner_job")):
                    raise invalid("Managed mode requires owner PID, creation time and Job name")
                owner = verify_owner(args["owner_pid"], args["owner_created"], args["owner_job"])
            options["telemetry"] = configuration(dict(options["telemetry"],
                **{field: value for field, value in (("mode", args.get("telemetry")),
                   ("intervalMs", args.get("intervalMs"))) if value is not None}))
            return serve(Dispatcher(workspace, options, serve=True), owner=owner,
                         heartbeat=args.get("heartbeat", False))
        command = group + "." + args.pop("action")
        if command == "hardware.monitor":
            if mode == "json":
                raise invalid("hardware monitor requires text or jsonl")
            interval = configuration(dict(options["telemetry"], **args))["intervalMs"]
            return monitor(Dispatcher(workspace, options), mode, interval)
        source = args.pop("request", None)
        feather = args.pop("enableFeather", None) if command == "ai.run" else None
        style = args.get("preserveOriginalStyle")
        if source:
            args = dict(args, **read_object(source))
        if command == "ai.run" and style is not None:
            args["preserveOriginalStyle"] = style
        if feather is not None:
            composition = args.get("composition", {})
            if not isinstance(composition, dict):
                raise invalid("composition must be an object")
            args["composition"] = dict(composition, enableFeather=feather)
        if isinstance(args.get("compression"), str) and args["compression"].isdigit():
            args["compression"] = int(args["compression"])
        for field in ("dryRun", "confirmDiscard"):
            if isinstance(args.get(field), str):
                args[field] = args[field] == "true"
        return run(Dispatcher(workspace, options), command, args, mode)
    except Exception as error:
        failure = classify(error)
        output(response("cli", error=failure), mode)
        return exit_code(failure.code)
    finally:
        for key, value in temp_environment.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
