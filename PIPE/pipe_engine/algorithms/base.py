"""Parameter schemas and validation for the core image tools."""

import math
import re

from pipe_engine.core.errors import invalid


def number(default, minimum, maximum, kind="number"):
    return dict(type=kind, default=default, minimum=minimum, maximum=maximum)


def choice(default, *values):
    return dict(type="string", default=default, enum=list(values))


def validate(schema, values):
    if not isinstance(values, dict):
        raise invalid("Algorithm parameters must be an object")
    unknown = values.keys() - schema.keys()
    if unknown:
        raise invalid(f"Unsupported algorithm parameters: {', '.join(sorted(unknown))}")
    result = {}
    for key, rule in schema.items():
        value = values.get(key, rule.get("default"))
        if key not in values and value is None:
            result[key] = None
            continue
        if rule["type"] == "string":
            valid = isinstance(value, str) and (
                value in rule["enum"] if "enum" in rule else re.fullmatch(rule["pattern"], value))
        else:
            valid_type = type(value) is int or (rule["type"] == "number" and type(value) is float)
            valid = valid_type and rule["minimum"] <= value <= rule["maximum"] and math.isfinite(value)
            if "enum" in rule:
                valid = valid and value in rule["enum"]
        if not valid:
            raise invalid(f"Invalid value for {key}")
        result[key] = value
    return result
