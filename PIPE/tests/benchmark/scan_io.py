"""Opt-in large TIFF round-trip. Run from the project with the venv's Python."""

import argparse
import json
from pathlib import Path
from statistics import quantiles
import subprocess
import sys
import tempfile
from time import monotonic

import numpy as np
import psutil
import pyvips
import tifffile

ROOT = Path(__file__).resolve().parents[2]


def measure(directory, *args):
    started = monotonic()
    with tempfile.TemporaryFile() as stdout:
        child = subprocess.Popen([sys.executable, "-B", str(ROOT / "pipe_main.py"),
                                  "--workspace", str(directory), "--output-format", "jsonl",
                                  *map(str, args)], stdout=stdout)
        process = psutil.Process(child.pid)
        peak = 0
        while child.poll() is None:
            try:
                children = [process, *process.children(recursive=True)]
                peak = max(peak, sum(p.memory_info().rss for p in children))
            except psutil.NoSuchProcess:
                pass
            try:
                child.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                continue
        stdout.seek(0)
        messages = [json.loads(line) for line in stdout]
    result = messages[-1]
    if child.returncode:
        raise RuntimeError(result)
    events = [message for message in messages if message.get("event") == "task.phase"]
    phases = {message["data"]["phase"]: message["data"]["elapsedMs"] for message in events}
    return dict(peakRssMiB=round(peak / 2**20, 1), elapsedSeconds=round(monotonic() - started, 2),
                phasesMs=phases, result=result["data"])


def make_scan(path, width, height, dtype, channels, compression, big):
    rng = np.random.default_rng(25)

    def tiles():
        for _ in range(((width + 255) // 256) * ((height + 255) // 256)):
            shape = (256, 256, channels) if channels == 3 else (256, 256)
            yield rng.integers(0, 2 ** (np.dtype(dtype).itemsize * 8), shape, dtype=dtype)

    shape = (height, width, channels) if channels == 3 else (height, width)
    tifffile.imwrite(path, data=tiles(), shape=shape, dtype=dtype, tile=(256, 256),
                     photometric="rgb" if channels == 3 else "minisblack", bigtiff=big,
                     compression=compression, resolution=(450, 300), resolutionunit="INCH",
                     maxworkers=2)


def measure_session(directory, source, width, height):
    command = [sys.executable, "-B", str(ROOT / "pipe_main.py"), "serve",
               "--workspace", str(directory)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as pipe:
        def read():
            return json.loads(pipe.stdout.readline())

        def send(request_id, command, parameters, **context):
            request = dict(protocolVersion="1.1", requestId=str(request_id), command=command,
                           parameters=parameters, **context)
            pipe.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            pipe.stdin.flush()

        def await_task():
            while True:
                message = read()
                if message.get("ok") is False or message.get("event") == "task.failed":
                    raise RuntimeError(message)
                if message.get("event") == "task.completed":
                    return message["data"]

        try:
            assert read()["event"] == "engine.ready"
            started = monotonic()
            send(0, "image.open", {"input": str(source)})
            first_preview = None
            while True:
                message = read()
                if message.get("ok") is False or message.get("event") == "task.failed":
                    raise RuntimeError(message)
                if message.get("data", {}).get("sourcePreview"):
                    first_preview = (monotonic() - started) * 1000
                if message.get("event") == "task.completed":
                    opened = message["data"]
                    break
            imported = (monotonic() - started) * 1000
            assert first_preview is not None
            context = {"sessionId": opened["sessionId"], "baseVersion": opened["version"]}
            timings = []
            for index in range(1, 21):
                params = {"level": 0, "col": (index * 7) % ((width + 511) // 512),
                          "row": (index * 11) % ((height + 511) // 512)}
                started = monotonic()
                send(index, "image.tile", params, **context)
                await_task()
                timings.append((monotonic() - started) * 1000)
            started = monotonic()
            send(21, "edit.run", {"operation": "contrast", "parameters": {"factor": 1.2}}, **context)
            await_task()
            edited_ms = (monotonic() - started) * 1000
            root = Path(opened["preview"]["path"]).parent.parent
            disk = sum(path.stat().st_size for path in (root / "blocks").iterdir())
            return dict(firstSessionPreviewMs=round(first_preview),
                        sessionImportMs=round(imported - first_preview),
                        tileP95Ms=round(quantiles(timings, n=20, method="inclusive")[-1], 2),
                        fullEditMs=round(edited_ms), blockDiskMiB=round(disk / 2**20, 1))
        finally:
            pipe.stdin.close()
            for _ in pipe.stdout:
                pass
            assert pipe.wait(timeout=30) == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--sample", type=Path, help="Also measure an existing image")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pipe-scan-", dir=args.workspace) as work:
        directory = Path(work)
        inputs = []
        for label, width, height, dtype, channels, compression, big in (
            ("rgb8-plain", 9216, 7680, np.uint8, 3, None, False),
            ("gray16-deflate-bigtiff", 11264, 9472, np.uint16, 1, "deflate", True),
        ):
            source = directory / f"{label}-源.tif"
            make_scan(source, width, height, dtype, channels, compression, big)
            inputs.append((source, width, height, dtype, channels))
        for source, width, height, dtype, channels in inputs:
            preview = measure(directory, "image", "preview", "--input", source,
                              "--max-width", 512, "--max-height", 512)
            output = source.with_name(f"{source.stem}-结果.tif")
            saved = measure(directory, "image", "convert", "--input", source, "--output", output,
                            "--format", "bigtiff", "--compression", "none")
            pyvips.cache_set_max(0)
            before, after = (pyvips.Image.tiffload(str(path), access="sequential", fail_on="error")
                             for path in (source, output))
            assert (before.width, before.height, before.format, before.bands) == (
                after.width, after.height, after.format, after.bands)
            for y in range(0, height, 128):
                a, b = (image.crop(0, y, width, min(128, height-y)).write_to_memory()
                        for image in (before, after))
                assert bytes(a) == bytes(b), f"Pixel difference at row block {y}"
            del before, after
            print(json.dumps(dict(sample=source.name, inputMiB=round(source.stat().st_size / 2**20, 1),
                                  outputMiB=round(output.stat().st_size / 2**20, 1),
                                  width=width, height=height, pixelDifference=0,
                                  previewSeconds=preview["elapsedSeconds"],
                                  previewPeakRssMiB=preview["peakRssMiB"],
                                  convertSeconds=saved["elapsedSeconds"],
                                  convertPeakRssMiB=saved["peakRssMiB"],
                                  importMs=saved["phasesMs"]["saving"] - saved["phasesMs"]["importing"],
                                  **measure_session(directory, source, width, height)),
                             ensure_ascii=False), flush=True)
        if args.sample:
            result = measure(directory, "image", "preview", "--input", args.sample)
            print(json.dumps(dict(sample=args.sample.name, previewSeconds=result["elapsedSeconds"],
                                  previewPeakRssMiB=result["peakRssMiB"]),
                             ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
