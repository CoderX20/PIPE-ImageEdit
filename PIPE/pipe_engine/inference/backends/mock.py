"""Deterministic offline backend for exercising protocol clients."""

from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.imaging.region import integer

INFO = {"id": "mock", "available": True, "simulated": True, "capabilities": ["simulate"]}
MODEL = {"id": "mock", "backend": "mock", "status": "ready", "capabilities": ["simulate"]}


def infer(params, task):
    if params.get("operation", "simulate") != "simulate" or params.get("modelId", "mock") != "mock":
        raise EngineError("CAPABILITY_MISSING", "The mock backend only supports simulate")
    options = params.get("inference", {})
    if not isinstance(options, dict) or options.keys() - {"steps", "delayMs", "fail"}:
        raise invalid("Mock inference accepts steps, delayMs and fail")
    steps = integer(options.get("steps", 4), "steps", 1)
    delay = integer(options.get("delayMs", 20), "delayMs")
    fail = options.get("fail", False)
    if steps > 100 or delay > 1000 or type(fail) is not bool:
        raise invalid("Mock inference requires steps <= 100, delayMs <= 1000 and a boolean fail")
    task.phase("inference", "Running mock inference")
    for step in range(1, steps + 1):
        task.cancelled.wait(delay / 1000)
        task.check()
        task.progress(step / steps, f"Completed mock step {step}")
        if fail:
            raise EngineError("BACKEND_FAILED", "Requested simulated backend failure")
    return {"backend": "mock", "simulated": True, "steps": steps}
