"""Exercise color matching through CLI and JSONL with a deterministic CPU model."""

import json
import struct

import numpy as np
from PIL import Image
import pytest

from test_stage_1_to_3 import client, cli
from test_inference_telemetry import field, value_info


OPERATIONS = {"color_lab_match", "color_statistics_match", "color_robust_linear", "color_histogram_match"}


def model_file(tmp_path):
    def tensor(name, value):
        return field(2, 1) + field(8, name) + field(9, struct.pack("<f", value))

    def node(operation, inputs, output):
        return b"".join(field(1, name) for name in inputs) + field(2, output) + field(4, operation)

    graph = (field(1, node("Mul", ("X", "scale"), "scaled")) +
             field(1, node("Add", ("scaled", "offset"), "Y")) +
             field(2, "AffineFixture") + field(5, tensor("scale", .68)) + field(5, tensor("offset", .04)) +
             field(11, value_info("X", 3)) + field(12, value_info("Y", 3)))
    (tmp_path / "affine.onnx").write_bytes(field(1, 8) + field(7, graph) + field(8, field(2, 11)))
    manifest = tmp_path / "affine.json"
    manifest.write_text(json.dumps(dict(schemaVersion="1.0", id="affine", format="onnx", backend="onnx",
                                        architecture="test", profile="rgb", files={"model": "affine.onnx"})))
    return manifest


def test_color_reference_lifecycle(client, tmp_path):
    pytest.importorskip("onnxruntime")
    assert cli(tmp_path, "model", "add", "--manifest", model_file(tmp_path))["ok"]
    assert OPERATIONS <= set(client.request("engine.capabilities")[0]["result"]["operations"])
    results = client.request("edit.list")[0]["result"]["operations"]
    assert OPERATIONS <= {item["operation"] if isinstance(item, dict) else item for item in results}
    for operation in OPERATIONS:
        assert client.request("edit.describe", dict(operation=operation))[0]["result"]["schema"]["additionalProperties"] is False

    pixels = np.random.default_rng(9).integers(25, 150, (96, 96, 3), dtype=np.uint8)
    source = tmp_path / "input.png"
    Image.fromarray(pixels).save(source)
    opened = client.request("image.open", dict(input=str(source)), task=True)[0]
    session = dict(sessionId=opened["sessionId"])
    v1 = opened["data"]["version"]
    region = dict(type="rectangle", x=26, y=26, width=42, height=42)
    edit = dict(operation="restore", modelId="affine", region=region,
                composition=dict(contextPadding=20, alignment="none", enableFeather=False))
    ai = client.request("ai.run", edit, task=True, baseVersion=v1, **session)[0]
    assert ai["event"] == "task.completed", ai
    v2 = ai["data"]["version"]
    token = ai["data"]["colorReferenceId"]
    assert ai["data"]["colorReferenceRegion"] == region
    match = dict(operation="color_robust_linear", region=region,
                 parameters=dict(referenceMode="ai_context", referenceId=token, featherPixels=0))

    def save(version, name):
        output = tmp_path / name
        result = client.request("image.save_as", dict(output=str(output)), task=True,
                                baseVersion=version, **session)[0]
        assert result["event"] == "task.completed", result
        return np.asarray(Image.open(output))

    ai_pixels = save(v2, "ai.png")
    area = np.s_[26:68, 26:68]
    expected = np.rint(pixels[area].astype(np.float32)*.68 + .04*255)
    np.testing.assert_allclose(ai_pixels[area], expected, atol=1)
    other = client.request("image.open", dict(input=str(source)), task=True)[0]
    stale = client.request("edit.run", match, task=True, baseVersion=other["data"]["version"],
                           sessionId=other["sessionId"])[0]
    assert stale["event"] == "task.failed", stale
    wrong = client.request("edit.run", dict(match, region=dict(region, x=27)), task=True, baseVersion=v2, **session)[0]
    assert wrong["event"] == "task.failed", wrong
    invalid_version = client.request("edit.run", match, task=True, baseVersion=v1, **session)[0]
    assert invalid_version["event"] == "task.failed", invalid_version
    zero = dict(match, parameters=dict(match["parameters"], strength=0))
    assert client.request("edit.run", zero, task=True, baseVersion=v2, **session)[0]["data"]["version"] == v2

    corrected = client.request("edit.run", match, task=True, baseVersion=v2, **session)[0]
    assert corrected["event"] == "task.completed", corrected
    v3 = corrected["data"]["version"]
    result = save(v3, "corrected.png")
    inside = np.zeros(pixels.shape[:2], bool)
    inside[area] = True
    np.testing.assert_array_equal(result[~inside], pixels[~inside])
    np.testing.assert_allclose(result[area], pixels[area], atol=2)
    retained = dict(retainVersions=[v1, v2, v3])
    assert "colorReferenceId" not in client.request("image.retain", retained, baseVersion=v3, **session)[0]["result"]
    assert client.request("image.retain", retained, baseVersion=v2, **session)[0]["result"]["colorReferenceId"] == token
    clean = client.request("cache.clean", dict(scope="session", dryRun=False), **session)[0]["result"]
    assert clean["reclaimedBytes"] > 0 and not clean["failures"], clean
    assert client.request("edit.run", match, task=True, baseVersion=v2, **session)[0]["event"] == "task.failed"
