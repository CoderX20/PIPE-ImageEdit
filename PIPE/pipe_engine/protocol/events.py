"""Create timestamped JSONL events."""

from datetime import datetime, timezone

from pipe_engine.protocol.request import VERSION


def event(name, data, **context):
    return dict(protocolVersion=VERSION, event=name, timestamp=datetime.now(timezone.utc).isoformat(),
                data=data, **{key: value for key, value in context.items() if value is not None})
