"""Parameter schemas and validation for the core image tools."""

import math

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
        value = values.get(key, rule["default"])
        if rule["type"] == "string":
            valid = value in rule["enum"]
        else:
            valid_type = type(value) is int or (rule["type"] == "number" and type(value) is float)
            valid = valid_type and rule["minimum"] <= value <= rule["maximum"] and math.isfinite(value)
        if not valid:
            raise invalid(f"Invalid value for {key}")
        result[key] = value
    return result
