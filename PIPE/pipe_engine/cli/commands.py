"""Single-run command responses and event output."""

import json
import sys
from time import sleep

from pipe_engine.core.dispatcher import LONG
from pipe_engine.core.errors import classify, exit_code
from pipe_engine.core.task import Task
from pipe_engine.protocol.events import event
from pipe_engine.protocol.request import Request
from pipe_engine.protocol.response import response
from pipe_engine.protocol.transport import encode
from pipe_engine.telemetry.metrics import Sampler


def write_jsonl(value):
    sys.stdout.buffer.write(encode(value))
    sys.stdout.buffer.flush()


def output(value, mode):
    if mode == "jsonl":
        write_jsonl(value)
    elif mode == "json":
        print(json.dumps(value, ensure_ascii=False))
    elif value["ok"]:
        for key, data in value["result"].items():
            print(f"{key}: {data}")
    else:
        print(f'{value["error"]["code"]}: {value["error"]["message"]}', file=sys.stderr)


def run(dispatcher, command, params, mode):
    request = Request("cli", command, params, None, None)
    try:
        if command in LONG:
            task = Task(request, write_jsonl if mode == "jsonl" else lambda _: None,
                        log_level=dispatcher.options["log_level"])
            task.memory_limit = dispatcher.options["memory_limit"]
            if mode == "jsonl":
                write_jsonl(response(request.id, {"taskId": task.id}))
            result, failure = task.run(dispatcher.run)
            if mode == "jsonl":
                return exit_code(failure.code) if failure else 0
        else:
            result, failure = dispatcher.run(request), None
        output(response(request.id, result, failure), mode)
        return exit_code(failure.code) if failure else 0
    except Exception as error:
        failure = classify(error)
        output(response(request.id, error=failure), mode)
        return exit_code(failure.code)
    finally:
        dispatcher.close()


def monitor(dispatcher, mode, interval):
    sampler = Sampler(dispatcher.root)
    try:
        while True:
            data = sampler.sample(dispatcher.options["telemetry"]["metrics"])
            if mode == "jsonl":
                write_jsonl(event("hardware.metrics", data))
            else:
                output(response("cli", data), mode)
                sys.stdout.flush()
            sleep(interval / 1000)
    except KeyboardInterrupt:
        return 0
    finally:
        sampler.close()
        dispatcher.close()
