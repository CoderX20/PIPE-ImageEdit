"""Persistent STDIO service with one writer and a serialized command worker."""

from concurrent.futures import ThreadPoolExecutor
import os
from queue import Queue
import sys
from threading import Event, Thread, Timer
from time import monotonic
from uuid import uuid4

import psutil

from pipe_engine.core.dispatcher import CONTROL, LONG
from pipe_engine.core.errors import classify, invalid
from pipe_engine.core.task import Task
from pipe_engine.protocol.events import event
from pipe_engine.protocol.request import VERSION, parse
from pipe_engine.protocol.response import response
from pipe_engine.protocol.transport import decode, encode
from pipe_engine.telemetry.service import Telemetry


def serve(dispatcher, source=None, sink=None, owner=None, heartbeat=False):
    source = sys.stdin.buffer if source is None else source
    sink = sys.stdout.buffer if sink is None else sink
    queue = Queue()
    tasks = {}
    seen = set()
    write_errors = []
    stopping = Event()
    last_heartbeat = monotonic()
    graceful = False

    def writer():
        while (message := queue.get()) is not None:
            try:
                sink.write(encode(message))
                sink.flush()
            except (OSError, ValueError) as error:
                write_errors.append(error)
                return

    thread = Thread(target=writer)
    thread.start()
    queue.put(event("engine.ready", {"protocolVersion": VERSION, "instanceId": dispatcher.cache.id,
                                     "managed": owner is not None,
                                     "startupCleanup": dispatcher.startup_cleanup}))
    telemetry = Telemetry(dispatcher.root, dispatcher.options["telemetry"], queue.put)

    def execute_task(task):
        def monitored(request, active_task):
            telemetry.task(active_task)
            try:
                return dispatcher.run(request, active_task)
            finally:
                telemetry.task(None)

        task.run(monitored)

    def sync(request):
        def emit(message):
            message.pop("taskId", None)
            queue.put(message)

        try:
            result = dispatcher.run(request, Task(request, emit))
            queue.put(response(request.id, result))
        except Exception as error:
            queue.put(response(request.id, error=classify(error)))

    def handle_task_status(request):
        task_id = request.params.get("taskId")
        if not isinstance(task_id, str) or task_id not in tasks:
            raise invalid("Unknown or missing taskId")
        task = tasks[task_id]
        if request.command == "task.cancel":
            return task.cancel()
        if request.command == "task.terminate":
            return task.terminate()
        return task.snapshot()

    def processes():
        active = {}
        for item in list(tasks.values()):
            worker = item.worker
            if worker is not None:
                active[worker.child.pid] = (item.id, item.role)
        parent = psutil.Process()
        rows = []
        for proc in [parent, *parent.children(recursive=True)]:
            try:
                _, (task_id, role) = next(((p.pid, active[p.pid]) for p in (proc, *proc.parents())
                                           if p.pid in active), (None, (None, None)))
                rows.append(dict(pid=proc.pid, created=proc.create_time(), taskId=task_id,
                                 role=role or ("engine" if proc.pid == parent.pid else "worker"),
                                 status=proc.status(), rssBytes=proc.memory_info().rss))
            except psutil.Error:
                continue
        return dict(instanceId=dispatcher.cache.id, processes=rows)

    def stop_tasks():
        for task in list(tasks.values()):
            task.cancel()
        def force():
            for task in list(tasks.values()):
                task.terminate()
        timer = Timer(dispatcher.options["shutdown_ms"] / 1000, force)
        timer.daemon = True
        timer.start()
        return timer

    def watch_owner():
        while not stopping.wait(0.25):
            if ((owner is not None and not owner.is_running()) or
                    (heartbeat and (monotonic()-last_heartbeat)*1000 > dispatcher.options["heartbeat_ms"])):
                for task in list(tasks.values()):
                    task.terminate()
                # A blocked stdin reader cannot prevent the OS from releasing worker Jobs.
                os._exit(1)

    if owner is not None or heartbeat:
        Thread(target=watch_owner, daemon=True).start()

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            for line in source:
                if write_errors:
                    break
                request_id = None
                try:
                    try:
                        value = decode(line)
                    except (ValueError, UnicodeError) as error:
                        raise invalid(f"Invalid JSONL request: {error}") from error
                    if isinstance(value, dict) and isinstance(value.get("requestId"), str):
                        request_id = value["requestId"]
                        if request_id in seen:
                            raise invalid("Duplicate requestId")
                        seen.add(request_id)
                    request = parse(value)
                    if request.command == "engine.shutdown":
                        graceful = True
                        queue.put(response(request.id, {"status": "shutting_down"}))
                        break
                    if request.command == "engine.heartbeat":
                        last_heartbeat = monotonic()
                        queue.put(response(request.id, {"alive": True}))
                    elif request.command == "engine.processes":
                        queue.put(response(request.id, processes()))
                    elif request.command == "telemetry.configure":
                        queue.put(response(request.id, telemetry.configure(request.params)))
                    elif request.command in CONTROL:
                        queue.put(response(request.id, handle_task_status(request)))
                    elif request.command in LONG:
                        session = uuid4().hex if request.command == "image.open" else None
                        task = Task(request, queue.put, session, log_level=dispatcher.options["log_level"])
                        task.memory_limit = dispatcher.options["memory_limit"]
                        tasks[task.id] = task
                        result = {"taskId": task.id}
                        if task.session is not None:
                            result["sessionId"] = task.session
                        queue.put(response(request.id, result))
                        executor.submit(execute_task, task)
                    else:
                        executor.submit(sync, request)
                except Exception as error:
                    queue.put(response(request_id, error=classify(error)))
            timer = stop_tasks()
            try:
                executor.submit(dispatcher.close, recover=owner is not None and not graceful).result()
            finally:
                timer.cancel()
    finally:
        stopping.set()
        telemetry.close()
        queue.put(event("engine.shutdown", {}))
        queue.put(None)
        thread.join()
    return int(bool(write_errors))
