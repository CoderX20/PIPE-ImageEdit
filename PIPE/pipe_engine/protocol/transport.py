"""UTF-8 JSON Lines transport."""

import json

from pipe_engine.core.config import finite_float, reject_constant


def decode(line):
    return json.loads(line.decode("utf-8"), parse_constant=reject_constant, parse_float=finite_float)


def encode(message):
    return (json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            + "\n").encode("utf-8")
