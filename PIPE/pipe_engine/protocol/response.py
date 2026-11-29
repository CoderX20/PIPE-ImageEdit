"""Build protocol response envelopes."""

from pipe_engine.protocol.request import VERSION


def response(request_id, result=None, error=None):
    envelope = dict(protocolVersion=VERSION, requestId=request_id, ok=error is None)
    if error is None:
        envelope["result"] = result
    else:
        envelope["error"] = error.payload()
    return envelope
