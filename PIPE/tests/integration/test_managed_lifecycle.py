"""Windows process ownership, recovery and resource regression tests."""

import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

from PIL import Image
import psutil
import pytest

from pipe_engine.gui import ManagedClient
from test_stage_1_to_3 import ENTRY, cli

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows Job Object integration")


def wait_message(client, predicate, timeout=20):
    deadline = monotonic() + timeout
    while True:
        item = client.messages.get(timeout=max(0.05, deadline-monotonic()))
        assert item is not None, "Engine exited before sending the expected message"
        if predicate(item):
            return item
        if monotonic() >= deadline:
            pytest.fail("Engine response deadline exceeded")


def request(client, name, params=None, **context):
    identifier = client.send(name, params, **context)
    message = wait_message(client, lambda row: row.get("requestId") == identifier and "ok" in row)
    assert message["ok"], message
    return message["result"]


def terminal(client, task):
    return wait_message(client, lambda row: row.get("taskId") == task
                        and row.get("event") in ("task.completed", "task.cancelled", "task.failed"))


def running_processes(client, task):
    deadline = monotonic()+12
    while monotonic() < deadline:
        rows = request(client, "engine.processes")["processes"]
        owned = [row for row in rows if row["taskId"] == task]
        if len(owned) >= 2:
            return owned
        sleep(0.1)
    pytest.fail("Worker descendant was not attributed to its task")


def active(row):
    try:
        process = psutil.Process(row["pid"])
        return abs(process.create_time()-row["created"]) < 0.001 and process.is_running()
    except psutil.NoSuchProcess:
        return False


def gone(rows):
    deadline = monotonic()+8
    while any(active(row) for row in rows) and monotonic() < deadline:
        sleep(0.05)
    assert not any(active(row) for row in rows), rows


def stop(client, force=False):
    client.stop(force)
    if not force:
        assert client.child.wait(20) == 0
    client.close()


def test_job_isolation_and_explicit_termination(tmp_path):
    left, right = ManagedClient(tmp_path), ManagedClient(tmp_path)
    try:
        assert left.messages.get(timeout=15)["data"]["managed"]
        assert right.messages.get(timeout=15)["data"]["managed"]
        opts = {"inference": {"unresponsive": True}}
        task = request(left, "ai.run", opts)["taskId"]
        other = request(right, "ai.run", opts)["taskId"]
        first, second = running_processes(left, task), running_processes(right, other)
        assert request(left, "task.cancel", {"taskId": task})["accepted"]
        assert all(active(row) for row in first)
        at = monotonic()
        assert request(left, "task.terminate", {"taskId": task})["accepted"]
        result = terminal(left, task)
        assert result["event"] == "task.cancelled" and result["data"]["error"]["details"]["forced"]
        gone(first)
        assert all(active(row) for row in second)
        print(f"task termination {(monotonic()-at)*1000:.0f} ms")
        assert request(left, "engine.health")["status"] == "ok"
        request(right, "task.terminate", {"taskId": other})
        assert terminal(right, other)["event"] == "task.cancelled"
        gone(second)
    finally:
        stop(left)
        stop(right)


def test_engine_crash_recovery_and_workspace_safety(tmp_path):
    source, output = tmp_path / "图.png", tmp_path / "恢复.png"
    Image.new("RGB", (44, 28), (25, 30, 60)).save(source)
    original = source.read_bytes()
    client = ManagedClient(tmp_path)
    ready = client.messages.get(timeout=15)
    engine_root = tmp_path / ("engine-" + ready["data"]["instanceId"])
    try:
        opened = request(client, "image.open", {"input": str(source)})
        version = terminal(client, opened["taskId"])["data"]["version"]
        session = {"sessionId": opened["sessionId"], "baseVersion": version}
        edit = request(client, "edit.run", {"operation": "color_balance", "parameters": {"red": 2}}, **session)
        committed = terminal(client, edit["taskId"])
        assert committed["event"] == "task.completed", committed
        request(client, "image.retain", sessionId=session["sessionId"], baseVersion=committed["data"]["version"])
        worker = request(client, "ai.run", {"inference": {"unresponsive": True}})["taskId"]
        rows = running_processes(client, worker)
        engine = next(row for row in request(client, "engine.processes")["processes"] if row["role"] == "engine")
        assert active(engine)
        psutil.Process(engine["pid"]).kill()
        gone(rows)
    finally:
        stop(client, force=True)
    assert engine_root.exists()
    assert source.read_bytes() == original
    recovered = ManagedClient(tmp_path)
    try:
        first = recovered.messages.get(timeout=15)
        assert first["data"]["startupCleanup"]["reclaimedBytes"] > 0
        assert not engine_root.exists()
        candidates = request(recovered, "session.list")["recoveries"]
        assert len(candidates) == 1
        info = request(recovered, "session.recover", {"recoveryId": candidates[0]["recoveryId"]})
        assert info["dirty"] and info["version"] == committed["data"]["version"]
        saved = request(recovered, "image.save_as", {"output": str(output)}, sessionId=info["sessionId"])
        assert terminal(recovered, saved["taskId"])["event"] == "task.completed"
        with Image.open(output) as rendered:
            assert rendered.getpixel((0, 0)) == (50, 30, 60)
        assert source.read_bytes() == original
    finally:
        stop(recovered)


def test_identity_resource_limit_and_managed_stdin_disconnect(tmp_path):
    failed = subprocess.run([*ENTRY, "serve", "--owner-pid", str(os.getpid()),
                             "--owner-created", "1", "--owner-job", "Local\\invalid",
                             "--workspace", str(tmp_path)], capture_output=True, timeout=20)
    assert failed.returncode != 0
    assert json.loads(failed.stdout)["error"]["code"] == "OWNERSHIP_FAILED"

    client = ManagedClient(tmp_path)
    client.messages.get(timeout=15)
    client.stopped.set()
    source = tmp_path / "source.png"
    Image.new("RGB", (100, 100)).save(source)
    try:
        open_task = request(client, "image.open", {"input": str(source), "memoryLimitMB": 1})
        error = terminal(client, open_task["taskId"])
        assert error["data"]["error"]["code"] == "RESOURCE_EXHAUSTED"
        task = request(client, "ai.run", {"inference": {"unresponsive": True}, "timeoutMs": 500})
        assert terminal(client, task["taskId"])["data"]["error"]["code"] == "TIMEOUT"
        job = request(client, "ai.run", {"inference": {"unresponsive": True}})["taskId"]
        rows = running_processes(client, job)
        at = monotonic()
        client.child.stdin.close()
        assert client.child.wait(20) == 0
        gone(rows)
        print(f"stdin disconnect {(monotonic()-at)*1000:.0f} ms")
    finally:
        stop(client, force=True)


def test_cache_lock_and_reused_pid(tmp_path):
    import uuid
    from pipe_engine.core.cache import lock_file

    orphan = tmp_path / f"engine-{uuid.uuid4().hex}"
    orphan.mkdir()
    reused = psutil.Process()
    (orphan/"owner.json").write_text(json.dumps(dict(pid=reused.pid, created=reused.create_time()-60)))
    lease = orphan/"lease.lock"
    lease.write_bytes(b"x")
    payload = orphan/"orphan.bin"
    payload.write_bytes(b"x"*4096)
    with lease.open("r+b") as handle:
        lock_file(handle)
        report = cli(tmp_path, "cache", "clean", "--dry-run", "false")["result"]
        assert report["skippedBytes"] >= 4096 and payload.exists()
    client = ManagedClient(tmp_path)
    try:
        cleanup = client.messages.get(timeout=15)["data"]["startupCleanup"]
        assert cleanup["reclaimedBytes"] >= 4096 and not orphan.exists()
        assert request(client, "cache.info")["activeBytes"] > 0
    finally:
        stop(client)


def test_gui_owner_crash_reaps_its_engine_and_workers(tmp_path):
    code = """
import json, os, sys, time
from pipe_engine.gui import ManagedClient
c = ManagedClient(sys.argv[1])
assert c.messages.get(timeout=15)['data']['managed']
c.send('ai.run', {'inference': {'unresponsive': True}}, request_id='work')
while True:
    item = c.messages.get(timeout=10)
    if item.get('requestId') == 'work' and item.get('ok'):
        task = item['result']['taskId']
        break
until = time.monotonic() + 12
while time.monotonic() < until:
    id = c.send('engine.processes')
    while True:
        item = c.messages.get(timeout=10)
        if item.get('event') in ('task.failed', 'task.cancelled'):
            raise RuntimeError(item)
        if item.get('requestId') == id and item.get('ok'):
            rows = item['result']['processes']
            break
    if sum(row['taskId'] == task for row in rows) >= 2:
        print(json.dumps({'owner': os.getpid(), 'rows': rows}), flush=True)
        break
    time.sleep(0.05)
else:
    raise RuntimeError('Owned processes were not ready')
time.sleep(45)
"""
    with subprocess.Popen([sys.executable, "-B", "-c", code, str(tmp_path)],
                          stdout=subprocess.PIPE, text=True) as owner:
        try:
            record = json.loads(owner.stdout.readline())
            rows = record["rows"]
            assert any(row["role"] == "engine" for row in rows)
            at = monotonic()
            psutil.Process(record["owner"]).kill()
            gone(rows)
            print(f"GUI owner crash cleanup {(monotonic()-at)*1000:.0f} ms")
        finally:
            if owner.poll() is None:
                owner.kill()


def test_job_creation_failure_and_atomic_disk_full(tmp_path, monkeypatch):
    import errno

    from pipe_engine.core import processes
    from pipe_engine.core.errors import classify, EngineError
    from pipe_engine.imaging import io

    monkeypatch.setattr(processes, "create", lambda *args: None)
    with pytest.raises(EngineError, match="ownership"):
        processes.ProcessTree(ENTRY + ["--version"])

    destination = tmp_path / "源文件.png"
    Image.new("RGB", (3, 3)).save(destination)
    original = destination.read_bytes()

    def no_space(version, store, raw, pending, fmt, params, task):
        pending.write_bytes(b"incomplete")
        raise OSError(errno.ENOSPC, "injected disk full")

    with pytest.raises(OSError) as caught:
        io.save(None, None, tmp_path / "export.raw", destination, {"overwrite": True}, None,
                source=destination, fingerprint=io.signature(destination), prepare=no_space)
    assert classify(caught.value).code == "DISK_FULL"
    assert destination.read_bytes() == original
    assert not list(tmp_path.glob(".pipe-*"))
