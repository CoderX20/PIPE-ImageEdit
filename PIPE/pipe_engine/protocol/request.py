"""Validate the protocol envelope before dispatch."""

from dataclasses import dataclass
import re

from pipe_engine.core.errors import invalid

VERSION = "1.1"


@dataclass(frozen=True)
class Request:
    id: str
    command: str
    params: dict
    session: str | None
    base: int | None


def parse(value):
    if not isinstance(value, dict):
        raise invalid("A request must be a JSON object")
    request_id, command, version = (value.get(key) for key in ("requestId", "command", "protocolVersion"))
    if not isinstance(request_id, str) or not request_id.strip():
        raise invalid("requestId must be a nonempty string")
    if not isinstance(version, str) or not re.fullmatch(r"1\.\d+", version):
        raise invalid("Unsupported protocolVersion")
    if not isinstance(command, str) or not command:
        raise invalid("command must be a nonempty string")
    params, session = value.get("parameters", {}), value.get("sessionId")
    if not isinstance(params, dict):
        raise invalid("parameters must be an object")
    if session is not None and (not isinstance(session, str) or not session):
        raise invalid("sessionId must be a nonempty string")
    return Request(request_id, command, params, session, value.get("baseVersion"))
