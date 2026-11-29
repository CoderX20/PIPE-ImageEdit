"""End-to-end regressions for the first three PIPE stages."""

import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps
import pytest
import tifffile

ROOT = Path(__file__).resolve().parents[2]
ENTRY = [sys.executable, "-B", str(ROOT / "pipe_main.py")]


def cli(workspace, *args, code=0):
    proc = subprocess.run([*ENTRY, "--workspace", str(workspace), "--output-format", "json",
                           *map(str, args)], capture_output=True, encoding="utf-8", timeout=120)
    assert proc.returncode == code, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


class Client:
    def __init__(self, workspace, config):
        self.process = subprocess.Popen([*ENTRY, "serve", "--workspace", str(workspace),
                                         "--config", str(config)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                        encoding="utf-8")
        self.serial = 0
        assert self.read()["event"] == "engine.ready"

    def read(self):
        return json.loads(self.process.stdout.readline())

    def send(self, command, params=None, **fields):
        self.serial += 1
        request = dict(protocolVersion="1.1", requestId=str(self.serial), command=command,
                       parameters=params or {}, **fields)
        self.process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        self.process.stdin.flush()
        return request["requestId"]

    def request(self, command, params=None, *, task=False, **fields):
        request_id = self.send(command, params, **fields)
        messages = []
        while True:
            message = self.read()
            assert message["requestId"] == request_id
            messages.append(message)
            if "ok" in message and (not task or not message["ok"]):
                return message, messages
            if message.get("event") in ("task.completed", "task.failed", "task.cancelled"):
                assert messages[0]["ok"]
                assert messages[0]["result"]["taskId"] == message["taskId"]
                return message, messages

    def close(self):
        self.process.stdin.close()
        assert self.process.wait(timeout=30) == 0
        assert self.read()["event"] == "engine.shutdown"
        self.process.stdout.close()


@pytest.fixture
def client(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"image": {"tileSize": 32}}), encoding="utf-8")
    server = Client(tmp_path, config)
    try:
        yield server
    finally:
        server.close()


def test_mock_errors_and_protocol(client):
    result, messages = client.request("ai.run", {"inference": {"steps": 3, "delayMs": 0}}, task=True)
    assert result["event"] == "task.completed"
    assert [m["data"]["progress"] for m in messages if m.get("event") == "task.progress"] == [
        1/3, 2/3, 1.0]
    assert all(m.get("event") != "hardware.metrics" for m in messages)
    result, _ = client.request("ai.run", {"inference": {"fail": True}}, task=True)
    assert result["data"]["error"]["code"] == "BACKEND_FAILED"
    request_id = client.send("ai.run", {"inference": {"steps": 100, "delayMs": 100}})
    ack = client.read()
    assert ack["requestId"] == request_id
    stop_id = client.send("task.cancel", {"taskId": ack["result"]["taskId"]})
    received = []
    while not (any(m.get("requestId") == stop_id for m in received)
               and any(m.get("event") == "task.cancelled" for m in received)):
        received.append(client.read())
    assert any(m.get("result", {}).get("accepted") for m in received)
    assert client.request("engine.health")[0]["result"]["status"] == "ok"
    client.process.stdin.write('{"protocolVersion":"2.0","requestId":"错误","command":"engine.info"}\n')
    client.process.stdin.flush()
    assert client.read()["error"]["code"] == "INVALID_ARGUMENT"


@pytest.mark.parametrize("suffix", ["jpg", "png", "bmp", "tif", "webp"])
def test_mainstream_formats(tmp_path, suffix):
    source = tmp_path / "输入.png"
    original = np.random.default_rng(17).integers(0, 256, (73, 67, 3), dtype=np.uint8)
    Image.fromarray(original).save(source, dpi=(300, 200))
    output = tmp_path / f"输出.{suffix}"
    cli(tmp_path, "image", "convert", "--input", source, "--output", output)
    info = cli(tmp_path, "image", "info", "--input", output)["result"]
    assert (info["width"], info["height"], info["bitDepth"]) == (67, 73, 8)
    if suffix != "jpg":
        np.testing.assert_array_equal(np.asarray(Image.open(output)), original)


def test_grayscale_16bit_pages_and_failed_save(tmp_path):
    source = tmp_path / "扫描.tif"
    pixels = np.random.default_rng(9).integers(0, 65536, (73, 67), dtype=np.uint16)
    with tifffile.TiffWriter(source, bigtiff=True) as writer:
        writer.write(pixels, compression="deflate", resolution=(300, 200), resolutionunit="INCH")
        writer.write(pixels // 2)
    output = tmp_path / "高位深.png"
    cli(tmp_path, "image", "convert", "--input", source, "--output", output, "--page", 1)
    np.testing.assert_array_equal(np.asarray(Image.open(output)), pixels // 2)
    original = source.read_bytes()
    for destination in (source, tmp_path / "拒绝降位深.jpg"):
        expected = 2 if destination == source else 3
        cli(tmp_path, "image", "convert", "--input", source, "--output", destination,
            "--overwrite", code=expected)
        assert source.read_bytes() == original
    assert not list(tmp_path.glob(".pipe-*"))


def test_orientation_and_metadata(tmp_path):
    source, output = tmp_path / "预旋转.jpg", tmp_path / "已旋转.png"
    original = np.random.default_rng(18).integers(0, 256, (43, 51, 3), dtype=np.uint8)
    exif = Image.Exif()
    exif[274] = 6
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.fromarray(original).save(source, dpi=(300, 200), exif=exif, icc_profile=icc)
    cli(tmp_path, "image", "convert", "--input", source, "--output", output)
    with Image.open(output) as saved, Image.open(source) as jpeg:
        assert saved.size == (43, 51)
        assert saved.getexif().get(274, 1) == 1
        assert saved.info["icc_profile"] == icc
        assert saved.info["dpi"] == pytest.approx((200, 300), abs=0.1)
        np.testing.assert_array_equal(np.asarray(saved), np.asarray(ImageOps.exif_transpose(jpeg)))


def test_gaussian_across_tile_seams_and_source_changed(client, tmp_path):
    source, output = tmp_path / "16位.tif", tmp_path / "降噪.png"
    pixels = np.random.default_rng(7).integers(0, 65536, (67, 95), dtype=np.uint16)
    tifffile.imwrite(source, pixels)
    opened, _ = client.request("image.open", {"input": str(source)}, task=True)
    assert opened["event"] == "task.completed", opened
    session = {"sessionId": opened["sessionId"]}
    region = {"type": "rectangle", "x": 12, "y": 21, "width": 60, "height": 35}
    edited, _ = client.request("edit.run", {"operation": "denoise", "region": region,
                                             "parameters": {"method": "gaussian", "strength": 10}},
                                task=True, baseVersion=opened["data"]["version"], **session)
    assert edited["event"] == "task.completed", edited
    assert client.request("image.retain", baseVersion=edited["data"]["version"], **session)[0]["ok"]
    tifffile.imwrite(source, pixels[:5])
    external = source.read_bytes()
    failed, _ = client.request("image.save", {"overwrite": True}, task=True, **session)
    assert failed["data"]["error"]["code"] == "SOURCE_CHANGED"
    assert source.read_bytes() == external
    assert client.request("image.info", **session)[0]["result"]["dirty"]
    saved, _ = client.request("image.save_as", {"output": str(output)}, task=True, **session)
    assert saved["event"] == "task.completed", saved
    expected = pixels.copy()
    expected[21:56, 12:72] = cv2.GaussianBlur(pixels, (7, 7), 1)[21:56, 12:72]
    np.testing.assert_array_equal(np.asarray(Image.open(output)), expected)


def test_session_edits_preview_and_caller_retained_snapshots(client, tmp_path):
    source, output = tmp_path / "源图.png", tmp_path / "结果.png"
    pixels = np.random.default_rng(22).integers(0, 256, (67, 95, 4), dtype=np.uint8)
    Image.fromarray(pixels).save(source)
    opened, _ = client.request("image.open", {"input": str(source)}, task=True)
    session = {"sessionId": opened["sessionId"]}
    version = opened["data"]["version"]
    preview, _ = client.request("image.preview", {"maxWidth": 20, "maxHeight": 20}, task=True, **session)
    assert preview["event"] == "task.completed", preview
    assert max(preview["data"]["width"], preview["data"]["height"]) == 20
    tile, _ = client.request("image.tile", {"level": 0, "col": 2, "row": 2}, task=True, **session)
    np.testing.assert_array_equal(np.asarray(Image.open(tile["data"]["path"])), pixels[64:, 64:])
    region = {"type": "polygon", "points": [[20, 18], [70, 18], [20, 52]]}
    retained = [version]
    for index in range(16):
        operation, params = [
            ("mosaic", {"blockSize": 17}), ("sharpen", {"amount": 2}),
            ("contrast", {"factor": 1.1, "method": "clahe"}),
            ("color_balance", {"red": 0.75}), ("denoise", {"method": "gaussian"})
        ][index % 5]
        result, _ = client.request("edit.run", {"operation": operation, "region": region,
                                               "parameters": params},
                                   task=True, baseVersion=version, **session)
        assert result["event"] == "task.completed", result
        version = result["data"]["version"]
        assert client.request("image.info", **session)[0]["result"]["version"] == retained[-1]
        retained = (retained + [version])[-16:]
        assert client.request("image.retain", {"retainVersions": retained}, baseVersion=version, **session)[0]["ok"]
    stale, _ = client.request("edit.run", {"operation": "mosaic"}, task=True, baseVersion=1, **session)
    assert stale["data"]["error"]["code"] == "STALE_VERSION"
    saved, _ = client.request("image.save_as", {"output": str(output)}, task=True, **session)
    assert saved["data"]["dirty"] is False
    edited = np.asarray(Image.open(output))
    y, x = np.indices(pixels.shape[:2])
    inside = (x >= 20) & (y >= 18) & (34 * (x - 20) + 50 * (y - 18) <= 1700)
    np.testing.assert_array_equal(edited[~inside], pixels[~inside])
    np.testing.assert_array_equal(edited[..., 3], pixels[..., 3])
    assert np.any(edited[inside] != pixels[inside])
    for selected in (*reversed(retained), *retained):
        state = client.request("image.retain", {"retainVersions": retained}, baseVersion=selected, **session)[0]
        assert state["result"]["version"] == selected
        assert state["result"]["dirty"] is (selected != version)
    previous = retained[-2]
    crop = {"type": "rectangle", "x": 30, "y": 20, "width": 40, "height": 35}
    cropped, _ = client.request("edit.run", {"operation": "crop", "region": crop}, task=True,
                                baseVersion=previous, **session)
    assert cropped["data"]["image"]["width"] == 40
    assert cropped["data"]["image"]["height"] == 35
    assert client.request("image.retain", {"retainVersions": retained[:-1]},
                          baseVersion=cropped["data"]["version"], **session)[0]["ok"]
    assert client.request("image.info", baseVersion=version, **session)[0]["error"]["code"] == "STALE_VERSION"
    assert client.request("image.close", **session)[0]["ok"]
    assert not Path(tile["data"]["path"]).exists()
