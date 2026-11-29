"""Load local settings for the image pipeline."""

import json
import math

from pipe_engine.core.errors import invalid
from pipe_engine.imaging.region import integer
from pipe_engine.telemetry.service import configuration


def read_object(path):
    try:
        with open(path, encoding="utf-8-sig") as stream:
            value = json.load(stream, parse_constant=reject_constant, parse_float=finite_float)
    except (UnicodeError, ValueError) as error:
        raise invalid(f"Invalid JSON in {path}: {error}") from error
    if not isinstance(value, dict):
        raise invalid(f"Expected a JSON object in {path}")
    return value


def reject_constant(token):
    raise ValueError(f"Invalid JSON constant: {token}")


def finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        return reject_constant(token)
    return value


def settings(path):
    config = read_object(path) if path else {}
    for section in ("workspace", "image", "engine", "inference", "telemetry", "composition", "lifecycle"):
        if not isinstance(config.get(section, {}), dict):
            raise invalid(f"{section} must be an object")
    tile = integer(config.get("image", {}).get("tileSize", 512), "tileSize", 16)
    if tile > 2048:
        raise invalid("tileSize must be <= 2048")
    preserve = config.get("image", {}).get("preserveMetadata", True)
    engine = config.get("engine", {})
    log_level = engine.get("logLevel", "info")
    offline = engine.get("offline", True)
    if type(preserve) is not bool:
        raise invalid("preserveMetadata must be a boolean")
    if log_level not in ("debug", "info", "warning", "error") or type(offline) is not bool:
        raise invalid("Invalid engine.logLevel or engine.offline")
    inference = config.get("inference", {})
    lifecycle = config.get("lifecycle", {})
    recovery = config.get("workspace", {}).get("recoverUnsaved", True)
    if type(recovery) is not bool:
        raise invalid("workspace.recoverUnsaved must be a boolean")
    default_model = inference.get("defaultModel")
    if default_model is not None and (not isinstance(default_model, str) or not default_model):
        raise invalid("inference.defaultModel must be a model id or null")
    return dict(tile_size=tile,
                memory_cache=integer(config.get("image", {}).get("memoryCacheMB", 256),
                                     "memoryCacheMB") << 20,
                budget=integer(config.get("workspace", {}).get("maxCacheSizeMB", 20480),
                               "maxCacheSizeMB", 1) << 20,
                preserve=preserve,
                threads=integer(engine.get("threads", 0), "threads"),
                telemetry=configuration(config.get("telemetry", {})),
                composition=config.get("composition", {}),
                recovery=recovery,
                memory_limit=integer(engine.get("memoryLimitMB", 0), "memoryLimitMB") << 20,
                shutdown_ms=integer(lifecycle.get("shutdownGraceMs", 10000), "shutdownGraceMs", 1),
                heartbeat_ms=integer(lifecycle.get("heartbeatTimeoutMs", 15000), "heartbeatTimeoutMs", 1),
                model_idle_seconds=integer(inference.get("idleTimeoutSeconds", 600), "idleTimeoutSeconds", 1),
                default_model=default_model,
                log_level=log_level, offline=offline)
