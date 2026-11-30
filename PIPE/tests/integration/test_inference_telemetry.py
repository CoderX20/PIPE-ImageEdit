"""Run real, tiny CPU ONNX graphs through the public engine interfaces."""

import json
import os
import shutil
import struct

import numpy as np
from PIL import Image
import pytest

from test_stage_1_to_3 import ROOT, client, cli


def varint(value):
    output = bytearray()
    while value >= 128:
        output.append((value & 127) | 128)
        value >>= 7
    output.append(value)
    return bytes(output)


def field(tag, value):
    if type(value) is int:
        return varint(tag << 3) + varint(value)
    if isinstance(value, str):
        value = value.encode()
    return varint((tag << 3) | 2) + varint(len(value)) + value


def value_info(name, channels):
    shape = b"".join(field(1, field(1, n) if isinstance(n, int) else field(2, n))
                     for n in (1, channels, "height", "width"))
    tensor_type = field(1, 1) + field(2, shape)
    return field(1, name) + field(2, field(1, tensor_type))


def model_file(tmp_path, profile, bad=False):
    """Build an ONNX graph without a dependency on the ONNX authoring package."""
    model = tmp_path / f"{profile}.onnx"
    channels = 1 if profile == "matte" else 3
    initializer = b""
    node = field(2, "Y")
    if profile == "matte":
        axes = field(1, "axes") + field(8, 1) + field(20, 7)
        node += field(1, "X") + field(4, "ReduceMean") + field(5, axes)
    else:
        constant = field(2, 1) + field(8, "one") + field(9, struct.pack("<f", 1))
        initializer = field(5, constant)
        operands = ("X", "one") if bad else ("one", "X")
        node += b"".join(field(1, operand) for operand in operands) + field(4, "Sub")
    graph = (field(1, node) + field(2, "TestGraph") + initializer
             + field(11, value_info("X", 3)) + field(12, value_info("Y", channels)))
    model.write_bytes(field(1, 8) + field(7, graph) + field(8, field(2, 11)))
    manifest = tmp_path / f"{profile}.json"
    manifest.write_text(json.dumps(dict(schemaVersion="1.0", id=f"tiny-{profile}",
                                        backend="onnx", format="onnx", architecture="tiny-test",
                                        profile=profile, files={"model": model.name})), encoding="utf-8")
    return manifest


def test_onnx_candidate_and_retained_snapshots(client, tmp_path):
    pytest.importorskip("onnxruntime")
    manifest = model_file(tmp_path, "rgb")
    model = cli(tmp_path, "model", "add", "--manifest", manifest)["result"]
    assert model["capabilities"] == ["restoration"]
    assert "restore" in client.request("ai.list")[0]["result"]["operations"]
    assert client.request("model.load", {"id": model["id"]})[0]["result"]["status"] == "loaded"
    source = tmp_path / "测试.png"
    pixels = np.random.default_rng(21).integers(0, 256, (55, 64, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(source)
    opened, _ = client.request("image.open", {"input": str(source)}, task=True)
    session = {"sessionId": opened["sessionId"]}
    version = opened["data"]["version"]
    params = dict(operation="restore", modelId=model["id"],
                  composition=dict(contextPadding=0, alignment="none"),
                  region=dict(type="rectangle", x=9, y=7, width=33, height=27))
    stale, _ = client.request("ai.run", params, task=True, baseVersion=version+1, **session)
    assert stale["data"]["error"]["code"] == "STALE_VERSION"
    edited, events = client.request("ai.run", params, task=True, baseVersion=version, **session)
    assert edited["event"] == "task.completed", edited
    metrics = next(message["data"] for message in events if message.get("event") == "model.metrics")
    assert metrics["inputResolution"] == [33, 27]
    assert metrics["outputResolution"] == metrics["inputResolution"]
    assert metrics["inferenceElapsedMs"] >= 0 and metrics["tokensPerSecond"] is None
    assert client.request("image.info", **session)[0]["result"]["version"] == version
    assert client.request("model.unload", {"id": model["id"]})[0]["result"]["status"] == "ready"
    assert client.request("image.retain", {"retainVersions": [version]},
                          baseVersion=edited["data"]["version"], **session)[0]["ok"]
    output = tmp_path / "合成.png"
    saved, _ = client.request("image.save_as", {"output": str(output)}, task=True, **session)
    assert saved["event"] == "task.completed", saved
    expected = pixels.copy()
    expected[7:34, 9:42] = 255 - expected[7:34, 9:42]
    np.testing.assert_array_equal(np.asarray(Image.open(output)), expected)
    assert cli(tmp_path, "model", "remove", "--id", model["id"])["result"]["removed"]
    assert manifest.exists() and manifest.with_suffix(".onnx").exists()


def test_model_update_preserves_registration_and_portable_paths(client, tmp_path):
    pytest.importorskip("onnxruntime")
    folder = tmp_path / "应用 模型"
    folder.mkdir()
    original = model_file(folder, "rgb")
    weights = original.with_suffix(".onnx")
    inspected, _ = client.request("model.inspect_file", dict(input=str(weights), configure=True))
    assert inspected["result"]["manifest"]["backend"] == "onnx"
    data = json.loads(original.read_text(encoding="utf-8"))
    data["extra"] = {"preserve": True}
    original.write_text(json.dumps(data), encoding="utf-8")
    identifier = data["id"]
    assert client.request("model.add", {"manifest": str(original), "portable": True})[0]["ok"]
    assert not client.request("model.add", {"manifest": str(original)})[0]["ok"]
    config = client.request("model.config", {"id": identifier})[0]["result"]
    assert config == dict(manifest=data, manifestDirectory=str(folder))
    assert client.request("model.load", {"id": identifier})[0]["result"]["status"] == "loaded"
    updated = folder / "updated.json"
    draft = dict(config["manifest"], displayName="新名称", files={"model": "missing.onnx"})
    updated.write_text(json.dumps(draft), encoding="utf-8")
    params = dict(id=identifier, manifest=str(updated), portable=True)
    assert not client.request("model.update", params)[0]["ok"]
    assert client.request("model.info", {"id": identifier})[0]["result"]["status"] == "loaded"
    assert client.request("model.config", {"id": identifier})[0]["result"] == config
    draft["files"]["model"] = weights.name
    updated.write_text(json.dumps(draft), encoding="utf-8")
    assert client.request("model.update", params)[0]["result"]["status"] == "ready"
    assert client.request("model.config", {"id": identifier})[0]["result"]["manifest"] == draft
    assert json.loads(original.read_text(encoding="utf-8")) == data

    relocated = tmp_path / "relocated"
    shutil.copytree(folder, relocated / folder.name)
    shutil.copyfile(tmp_path / "model-registry.sqlite", relocated / "model-registry.sqlite")
    models = cli(relocated, "model", "list", "--check")["result"]["models"]
    model = next(item for item in models if item["id"] == identifier)
    assert model["weightsPath"] == str(relocated / folder.name / weights.name)
    assert model["status"] == "ready" and model["displayName"] == "新名称"
    assert cli(relocated, "model", "remove", "--id", identifier)["result"]["removed"]
    assert (relocated / folder.name / weights.name).exists()


def test_concave_onnx_roundtrip_preserves_notch_and_outside(client, tmp_path):
    pytest.importorskip("onnxruntime")
    manifest = model_file(tmp_path, "rgb")
    source = tmp_path / "source.png"
    original = np.random.default_rng(22).integers(0, 256, (74, 96, 3), dtype=np.uint8)
    Image.fromarray(original).save(source)
    opened, _ = client.request("image.open", {"input": str(source)}, task=True)
    session = {"sessionId": opened["sessionId"]}
    params = dict(operation="restore", manifest=str(manifest),
                  composition=dict(contextPadding=0, alignment="none"),
                  inference={"width": 80, "height": 64},
                  region={"type": "polygon", "points": [[5, 8], [79, 8], [79, 61],
                          [56, 61], [56, 27], [26, 27], [26, 61], [5, 61]]})
    result, _ = client.request("ai.run", params, task=True, baseVersion=opened["data"]["version"], **session)
    assert result["event"] == "task.completed", result
    metrics = result["data"]["inference"]
    assert metrics["inputResolution"] == metrics["outputResolution"] == [80, 64]
    output = tmp_path / "concave.png"
    saved, _ = client.request("image.save_as", {"output": str(output)}, task=True, baseVersion=result["data"]["version"], **session)
    assert saved["event"] == "task.completed", saved
    expected = original.copy()
    expected[8:62, 5:80] = 255 - expected[8:62, 5:80]
    expected[28:62, 27:56] = original[28:62, 27:56]
    np.testing.assert_array_equal(np.asarray(Image.open(output)), expected)


def test_onnx_matte_and_native_failure(client, tmp_path):
    pytest.importorskip("onnxruntime")
    source, output = tmp_path / "rgb.png", tmp_path / "matte.png"
    pixels = np.full((24, 28, 3), (30, 60, 90), dtype=np.uint8)
    Image.fromarray(pixels).save(source)
    matte = model_file(tmp_path, "matte")
    spec = tmp_path / "request.json"
    request = dict(input=str(source), output=str(output), manifest=str(matte),
                   operation="remove_background", region=dict(type="polygon",
                   points=[[4, 5], [12, 5], [4, 13]]))
    spec.write_text(json.dumps(request), encoding="utf-8")
    cli(tmp_path, "ai", "run", "--request", spec)
    rgba = np.asarray(Image.open(output))
    np.testing.assert_array_equal(rgba[..., :3], pixels)
    y, x = np.indices(pixels.shape[:2])
    inside = (x >= 4) & (y >= 5) & (x+y <= 17)
    assert np.all(rgba[..., 3][inside] == 60)
    assert np.all(rgba[..., 3][~inside] == 255)

    opened, _ = client.request("image.open", {"input": str(source)}, task=True)
    session = {"sessionId": opened["sessionId"]}
    failed, _ = client.request("ai.run", dict(operation="restore",
                               manifest=str(model_file(tmp_path, "rgb", bad=True))),
                               task=True, baseVersion=opened["data"]["version"], **session)
    assert failed["data"]["error"]["code"] == "BACKEND_FAILED", failed
    assert client.request("image.info", **session)[0]["result"]["dirty"] is False
    assert client.request("engine.health")[0]["result"]["status"] == "ok"


def test_runtime_telemetry_modes(client, tmp_path):
    sample = cli(tmp_path, "hardware", "info")["result"]
    assert sample["memory"]["totalBytes"] > 0
    assert sample["process"]["rssBytes"] > 0
    enabled = client.send("telemetry.configure", {"mode": "task", "intervalMs": 500,
                                                   "metrics": ["memory", "process"]})
    assert client.read()["requestId"] == enabled
    done, messages = client.request("ai.run", {"inference": {"steps": 8, "delayMs": 100}}, task=True)
    assert done["event"] == "task.completed"
    hardware = [message for message in messages if message.get("event") == "hardware.metrics"]
    assert hardware and all(set(message["data"]) == {"memory", "process"} for message in hardware)
    enabled = client.send("telemetry.configure", {"mode": "always", "intervalMs": 500})
    received = set()
    while not {"ack", "hardware"} <= received:
        message = client.read()
        if message.get("requestId") == enabled and message.get("ok"):
            received.add("ack")
        if message.get("event") == "hardware.metrics":
            assert "taskId" not in message
            received.add("hardware")
    disabled = client.send("telemetry.configure", {"mode": "off"})
    while client.read().get("requestId") != disabled:
        pass
    _, messages = client.request("ai.run", {"inference": {"steps": 7, "delayMs": 100}}, task=True)
    assert not any(message.get("event") == "hardware.metrics" for message in messages)


@pytest.mark.skipif(os.environ.get("PIPE_TEST_GGUF") != "1", reason="Requires local FLUX weights and GPU")
def test_local_flux_roi_and_hardware(client, tmp_path):
    components = ROOT.parent / "models" / "flux2-klein-4b"
    executable = ROOT / "backends" / "stable-diffusion.cpp" / "master-1127-79dc7ca-vulkan" / "sd-cli.exe"
    manifest = tmp_path / "local-flux.json"
    manifest.write_text(json.dumps(dict(id="local-flux", backend="stable-diffusion.cpp", format="gguf",
        architecture="flux2-klein", defaults=dict(guidanceScale=1.0), files=dict(
            executable=str(executable), diffusionModel=str(components / "flux-2-klein-4b-Q4_0.gguf"),
            textEncoder=str(components / "Qwen3-4B-Q4_K_M.gguf"),
            vae=str(components / "flux2-vae.safetensors")))), encoding="utf-8")
    source = ROOT / "backends" / "stable-diffusion.cpp" / "smoke" / "reference.png"
    opened, _ = client.request("image.open", {"input": str(source)}, task=True)
    session = {"sessionId": opened["sessionId"]}
    enabled = client.send("telemetry.configure", {"mode": "task", "intervalMs": 500,
                                                   "metrics": ["gpu", "memory", "process"]})
    assert client.read()["requestId"] == enabled
    result, events = client.request("ai.run", dict(operation="custom", manifest=str(manifest),
        prompt="Make the main object vivid blue and keep the composition",
        inference=dict(steps=4, seed=42),
        composition=dict(contextPadding=64, alignment="none"),
        region=dict(type="rectangle", x=80, y=64, width=192, height=200)),
        task=True, baseVersion=opened["data"]["version"], **session)
    assert result["event"] == "task.completed", result
    metrics = result["data"]["inference"]
    gpu = [item for entry in events if entry.get("event") == "hardware.metrics"
           for item in entry["data"].get("gpus") or [] if item["vramUsedBytes"] is not None]
    assert metrics["outputResolution"] == metrics["inputResolution"]
    assert metrics["sourceResolution"] == [320, 328]
    assert gpu and max(item["vramUsedBytes"] for item in gpu) > 0
    output = tmp_path / "局部编辑.png"
    saved, _ = client.request("image.save_as", {"output": str(output)}, task=True, baseVersion=result["data"]["version"], **session)
    assert saved["event"] == "task.completed", saved
    before = np.asarray(Image.open(source).convert("RGB"))
    after = np.asarray(Image.open(output))
    outside = np.ones(before.shape[:2], dtype=bool)
    outside[64:264, 80:272] = False
    np.testing.assert_array_equal(after[outside], before[outside])
    assert np.any(after[~outside] != before[~outside])
    print(json.dumps(dict(backendMs=metrics["backendElapsedMs"], samples=len(gpu),
                          peakTotalVramMiB=round(max(sample["vramUsedBytes"] for sample in gpu)/2**20, 1))))
