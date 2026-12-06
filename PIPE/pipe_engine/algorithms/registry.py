"""Core image tools operating on disk-backed regions."""

import math

import cv2
import numpy as np

from pipe_engine.algorithms.base import choice, number, validate
from pipe_engine.algorithms import color_matching
from pipe_engine.core.errors import invalid
from pipe_engine.imaging.mask import intersection, polygon_mask

TOOLS = {
    "sharpen": ("neighborhood", dict(amount=number(1.0, 0, 10), radius=number(1.5, 0.1, 100),
                                     threshold=number(0, 0, 255))),
    "contrast": ("statistics", dict(factor=number(1.0, 0, 10),
                                    method=choice("linear", "linear", "clahe"))),
    "color_balance": ("point", {key: number(1.0, 0, 10) for key in ("red", "green", "blue")}),
    "denoise": ("neighborhood", dict(method=choice("bilateral", "bilateral", "median", "gaussian", "nlm"),
                                    strength=number(10, 0, 100))),
    "crop": ("geometry", {}),
    "mosaic": ("block", dict(blockSize=number(16, 1, 2048, "integer"))),
    **{op: ("statistics", fields) for op, fields in color_matching.SCHEMAS.items()},
}


def describe(operation):
    if not isinstance(operation, str) or operation not in TOOLS:
        raise invalid(f"Unknown operation: {operation}")
    computation, fields = TOOLS[operation]
    return dict(operation=operation, computation=computation,
                bitDepths=[8, 16, 32, 64] if operation == "crop" else [8, 16],
                regions=["full", "rectangle"] if operation == "crop" else ["full", "rectangle", "polygon"],
                schema={"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
                        "properties": fields, "additionalProperties": False},
                methodBitDepths={"median": [8, 16], "gaussian": [8, 16],
                                 "bilateral": [8, 16], "nlm": [8]} if operation == "denoise" else {})


def crop(source, region, store, staged, task):
    x, y, width, height = region.bounds
    meta = dict(source.meta, width=width, height=height,
                estimatedDecodedBytes=width * height * source.meta["channels"] * source.meta["bitDepth"] // 8)
    blocks = {}
    for row, col in store.cells((0, 0, width, height)):
        task.check()
        tx, ty, w, h = store.box(meta, col, row)
        blocks[store.key(col, row)] = store.put(store.read(source, (x + tx, y + ty, w, h)), staged)
    return meta, blocks


def halo_for(operation, p):
    if operation == "sharpen":
        return math.ceil(3 * p["radius"])
    if operation == "denoise":
        method, strength = p["method"], p["strength"]
        return {"gaussian": math.ceil(3 * strength / 10),
                "bilateral": max(1, math.ceil(2 * strength / 10)),
                "median": 1 if strength <= 10 else 2, "nlm": 13}[method]
    return 0


def filtered(operation, pixels, p, maximum, halo):
    if operation == "sharpen":
        original = pixels.astype(np.float32)
        blur = cv2.GaussianBlur(original, (2 * halo + 1,) * 2, p["radius"]).reshape(pixels.shape)
        delta = original - blur
        delta[np.abs(delta) < p["threshold"] * maximum / 255] = 0
        return original + p["amount"] * delta
    if operation == "color_balance":
        return pixels * np.array([p["red"], p["green"], p["blue"]])
    if operation == "contrast":
        return (pixels - maximum / 2) * p["factor"] + maximum / 2
    method, strength = p["method"], p["strength"]
    if strength == 0:
        return pixels
    if method == "gaussian":
        result = cv2.GaussianBlur(pixels, (2 * halo + 1,) * 2, strength / 10)
    elif method == "median":
        result = cv2.medianBlur(pixels, 2 * halo + 1)
    elif method == "bilateral":
        result = cv2.bilateralFilter(pixels.astype(np.float32), 2 * halo + 1,
                                     strength * maximum / 255, max(0.1, strength / 10))
    else:
        result = np.stack([cv2.fastNlMeansDenoising(channel, None, strength, 7, 21)
                           for channel in np.moveaxis(pixels, -1, 0)], axis=-1)
    return result.reshape(pixels.shape)


def contrast_tables(source, store, task, channels, maximum, factor):
    """Collect clipped histograms on a global grid before applying local interpolation."""
    width, height = source.meta["width"], source.meta["height"]
    nx, ny = min(8, width), min(8, height)
    xs, ys = np.linspace(0, width, nx + 1, dtype=int), np.linspace(0, height, ny + 1, dtype=int)
    levels = maximum + 1
    lut = np.empty((ny, nx, channels, levels), dtype=source.meta["dtype"])
    for j in range(ny):
        for i in range(nx):
            task.check()
            cell = (int(xs[i]), int(ys[j]), int(xs[i+1] - xs[i]), int(ys[j+1] - ys[j]))
            hist = np.zeros((channels, levels), dtype=np.int64)
            for row, col in store.cells(cell):
                part = intersection(cell, store.box(source.meta, col, row))
                pixels = store.read(source, part)
                for c in range(channels):
                    hist[c] += np.bincount(pixels[..., c].ravel(), minlength=levels)
            clip = max(1, int((2 * factor) * cell[2] * cell[3] / levels))
            excess = np.maximum(hist - clip, 0).sum(axis=1)
            hist = np.minimum(hist, clip)
            for c, count in enumerate(excess):
                hist[c] += count // levels
                remainder = count % levels
                if remainder:
                    hist[c, np.arange(remainder) * levels // remainder] += 1
            lut[j, i] = np.rint(hist.cumsum(axis=1) * (maximum / (cell[2] * cell[3])))
    return lut, (xs[:-1] + xs[1:] - 1) / 2, (ys[:-1] + ys[1:] - 1) / 2


def apply_tables(pixels, box, tables):
    lut, centers_x, centers_y = tables
    x, y, w, h = box
    cols = np.interp(np.arange(x, x + w), centers_x, np.arange(len(centers_x)))[None, :]
    rows = np.interp(np.arange(y, y + h), centers_y, np.arange(len(centers_y)))[:, None]
    left, top = cols.astype(int), rows.astype(int)
    right, bottom = np.minimum(left + 1, lut.shape[1] - 1), np.minimum(top + 1, lut.shape[0] - 1)
    dx, dy = cols - left, rows - top
    out = np.empty(pixels.shape, dtype=np.float32)
    for c in range(pixels.shape[2]):
        values = pixels[..., c]
        a = lut[top, left, c, values] * (1 - dx) + lut[top, right, c, values] * dx
        b = lut[bottom, left, c, values] * (1 - dx) + lut[bottom, right, c, values] * dx
        out[..., c] = a * (1 - dy) + b * dy
    return out


def mosaic(source, store, box, channels, size):
    x, y, w, h = box
    if size == 1:
        return store.read(source, box)[..., :channels]
    left, top = x // size * size, y // size * size
    right = min((x + w + size - 1) // size * size, source.meta["width"])
    bottom = min((y + h + size - 1) // size * size, source.meta["height"])
    pixels = store.read(source, (left, top, right - left, bottom - top))[..., :channels]
    xs, ys = np.arange(0, right - left, size), np.arange(0, bottom - top, size)
    sums = np.add.reduceat(np.add.reduceat(pixels, ys, axis=0, dtype=np.int64),
                           xs, axis=1, dtype=np.int64)
    counts_x = np.diff(xs, append=right - left)
    counts_y = np.diff(ys, append=bottom - top)
    means = np.rint(sums / (counts_y[:, None, None] * counts_x[None, :, None]))
    return means[(np.arange(y, y+h) - top)[:, None] // size,
                 (np.arange(x, x+w) - left)[None, :] // size]


def execute(operation, source, region, parameters, store, staged, task, reference=None):
    info = describe(operation)
    p = validate(TOOLS[operation][1], parameters)
    if region.kind not in info["regions"]:
        raise invalid(f"{operation} does not support {region.kind} regions")
    if operation == "crop":
        return crop(source, region, store, staged, task)
    meta = source.meta
    if meta["dtype"] not in ("uint8", "uint16"):
        raise invalid(f"{operation} requires unsigned 8-bit or 16-bit pixels")
    if meta["colorSpace"] not in ("b-w", "grey16", "rgb", "srgb", "rgb16"):
        raise invalid(f"{operation} requires grayscale or RGB pixels")
    channels = meta["channels"] - int(meta["alpha"])
    if operation == "color_balance" and channels != 3:
        raise invalid("color_balance requires RGB pixels")
    if operation == "denoise" and p["method"] == "nlm" and meta["bitDepth"] != 8:
        raise invalid("nlm requires 8-bit pixels")
    maximum = 2 ** meta["bitDepth"] - 1
    if operation in color_matching.SCHEMAS:
        return color_matching.execute(operation, source, store, region, parameters, p, reference,
                                      staged, task, channels, maximum)
    tables = None
    if operation == "contrast" and p["method"] == "clahe" and p["factor"] > 0:
        task.phase("statistics", "Collecting global CLAHE histograms")
        tables = contrast_tables(source, store, task, channels, maximum, p["factor"])
        task.phase("processing", "Applying contrast")
    blocks = source.blocks.copy()
    cells = list(store.cells(region.bounds))
    halo = halo_for(operation, p)
    for index, (row, col) in enumerate(cells, 1):
        task.check()
        tile = store.box(meta, col, row)
        box = intersection(tile, region.bounds)
        x, y, w, h = box
        tx, ty, _, _ = tile
        original = store.read(source, tile)
        target = original[y-ty:y-ty+h, x-tx:x-tx+w, :channels]
        mask = polygon_mask(region.points, box) if region.kind == "polygon" else None
        if mask is not None and not mask.any():
            continue
        if operation == "mosaic":
            values = mosaic(source, store, box, channels, p["blockSize"])
        elif tables is not None:
            values = apply_tables(target, box, tables)
        elif operation == "contrast" and p["method"] == "clahe":
            values = target
        else:
            left, top = max(0, x - halo), max(0, y - halo)
            right = min(meta["width"], x + w + halo)
            bottom = min(meta["height"], y + h + halo)
            pixels = store.read(source, (left, top, right-left, bottom-top))[..., :channels]
            result = filtered(operation, pixels, p, maximum, halo)
            values = result[y-top:y-top+h, x-left:x-left+w]
        values = np.clip(np.rint(values), 0, maximum).astype(original.dtype)
        if mask is None:
            target[:] = values
        else:
            target[mask] = values[mask]
        blocks[store.key(col, row)] = store.put(original, staged)
        task.progress(index / len(cells), "Processed blocks")
    return meta, blocks
