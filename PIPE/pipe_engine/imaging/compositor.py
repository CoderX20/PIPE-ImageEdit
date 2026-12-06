"""Map an AI result into committed coordinates and protect unauthorized pixels."""

from decimal import Decimal
from math import ceil, isfinite

import cv2
import numpy as np

from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.imaging.io import flag
from pipe_engine.imaging.mask import intersection, polygon_mask
from pipe_engine.imaging.region import integer


GRAYSCALE = ("b-w", "grey16")
RGB = ("rgb", "srgb", "rgb16")


def prepare(version, store, region, options, backend):
    if not isinstance(options, dict) or options.keys() - {
            "preserveOutside", "contextPadding", "contextPaddingUnit", "featherRadius", "enableFeather",
            "alignment", "colorMatch"}:
        raise invalid("Unsupported composition options")
    if not flag(options, "preserveOutside", True):
        raise invalid("preserveOutside must be true")
    padding = options.get("contextPadding", 16)
    unit = options.get("contextPaddingUnit", "px")
    if unit == "px":
        integer(padding, "contextPadding")
    elif (unit != "percent" or type(padding) not in (int, float) or padding < 0
          or (type(padding) is float and not isfinite(padding))):
        raise invalid("contextPadding requires nonnegative pixels or a finite nonnegative percentage")
    feather = integer(options.get("featherRadius", 0 if backend == "onnx" else 4), "featherRadius")
    enable_feather = flag(options, "enableFeather", True)
    alignment = options.get("alignment", "auto")
    color_match = flag(options, "colorMatch")
    if feather > 128 or alignment not in ("auto", "none"):
        raise invalid("Invalid padding, feather radius or alignment")
    meta = version.meta
    grayscale = meta["colorSpace"] in GRAYSCALE
    if (meta["dtype"] not in ("uint8", "uint16") or meta["colorSpace"] not in GRAYSCALE + RGB
            or meta["channels"] != (1 if grayscale else 3) + int(meta["alpha"])):
        raise invalid("AI editing requires an unsigned 8-bit or 16-bit grayscale or RGB image (with optional alpha)")
    x, y, w, h = region.bounds
    dx = dy = 0
    if region.kind != "full":
        if unit == "px":
            dx = dy = padding
        else:
            dx = ceil(w * Decimal(str(min(padding, 100 * meta["width"]))) / 100)
            dy = ceil(h * Decimal(str(min(padding, 100 * meta["height"]))) / 100)
    left, top = max(0, x-dx), max(0, y-dy)
    right, bottom = min(meta["width"], x+w+dx), min(meta["height"], y+h+dy)
    box = (left, top, right-left, bottom-top)
    if box[2] * box[3] > 4096**2:
        raise EngineError("RESOURCE_EXHAUSTED", "AI region plus context exceeds 16 megapixels")
    source = store.read(version, box)[..., :1 if grayscale else 3].astype(np.float32) / (2**meta["bitDepth"]-1)
    if grayscale:
        source = np.repeat(source, 3, axis=2)
    if region.kind == "polygon":
        mask = polygon_mask(region.points, box)
    else:
        mask = np.zeros(source.shape[:2], dtype=bool)
        mask[y-top:y-top+h, x-left:x-left+w] = True
    return box, source, mask, feather if enable_feather else 0, alignment, color_match


def map_result(generated, source, mask, alignment, color_match, is_matte, *, whole_image=False,
               capture=None):
    shape_valid = (generated.shape in (mask.shape, (*mask.shape, 1)) if is_matte
                   else generated.shape == source.shape)
    if not shape_valid or not np.isfinite(generated).all():
        raise EngineError("BACKEND_FAILED", "Invalid generated pixels for the native source region")
    if is_matte:
        return generated.reshape(mask.shape)
    target = generated
    if alignment == "auto" and not whole_image:
        target = align_context(source, target, mask, capture)
    elif capture is not None:
        capture(None)
    if color_match and not mask.all():
        offset = source[~mask].mean(axis=0) - target[~mask].mean(axis=0)
        target = np.clip(target + offset, 0, 1)
    return target


def align_context(source, target, mask, capture=None):
    original = cv2.cvtColor(source, cv2.COLOR_RGB2GRAY)
    prediction = cv2.cvtColor(target, cv2.COLOR_RGB2GRAY)
    height, width = mask.shape
    distance = cv2.distanceTransform((~mask).astype(np.uint8), cv2.DIST_L2, 5)
    anchors = (distance >= 2) & (distance <= 64)
    # Keep the validation patches away from pixels exposed by an admissible shift.
    anchors[:8] = anchors[-8:] = False
    anchors[:, :8] = anchors[:, -8:] = False
    size = max(32, min(72, max(width, height) // 10))
    patches = []
    for y in range(0, height, size):
        for x in range(0, width, size):
            area = (slice(y, y + size), slice(x, x + size))
            valid = anchors[area]
            if np.count_nonzero(valid) < 48:
                continue
            values = original[area][valid]
            centered = values - values.mean()
            norm = np.linalg.norm(centered)
            if norm >= 0.012 * np.sqrt(len(values)):
                patches.append((area, valid, centered, norm))

    def agrees(candidate):
        if not patches:
            return False
        for area, valid, original_patch, original_norm in patches:
            values = candidate[area][valid]
            centered = values - values.mean()
            predicted_norm = np.linalg.norm(centered)
            if predicted_norm <= 1e-5 or np.dot(original_patch, centered) < 0.80 * original_norm * predicted_norm:
                return False
        return True

    # Preserve the existing coordinates whenever local anchors already agree.
    if agrees(prediction):
        if capture is not None:
            capture(None)
        return target
    reason = "different_geometry" if patches else "insufficient_context"
    failure = EngineError("AI_ALIGNMENT_FAILED", "Generated result does not match local image geometry",
                          {"reason": reason}, retryable=bool(patches))
    if not patches:
        raise failure
    try:
        _, transform = cv2.findTransformECC(
            original, prediction, np.eye(2, 3, dtype=np.float32), cv2.MOTION_TRANSLATION,
            (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 50, 1e-5), anchors.astype(np.uint8))
    except cv2.error as error:
        raise failure from error
    dx, dy = transform[:, 2]
    if not np.isfinite(transform).all() or np.hypot(dx, dy) > 8:
        raise failure
    x, y, w, h = cv2.boundingRect(mask.astype(np.uint8))
    if not (0 <= x + dx <= width - w and 0 <= y + dy <= height - h):
        raise failure
    flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
    coverage = cv2.warpAffine(np.ones(mask.shape, dtype=np.float32), transform, (width, height), flags=flags)
    if (coverage[mask] < 1).any():
        raise failure
    warped_gray = cv2.warpAffine(prediction, transform, (width, height), flags=flags)
    if not agrees(warped_gray):
        raise failure
    if capture is not None:
        capture(coverage)
    return cv2.warpAffine(target, transform, (width, height), flags=flags)


def apply(version, store, region, box, authorized, target, feather, matte, staged, task):
    meta = version.meta
    alpha_added = matte and not meta["alpha"]
    promote = not matte and meta["colorSpace"] in GRAYSCALE
    maximum = 2**meta["bitDepth"] - 1
    new_meta = meta
    if alpha_added or promote:
        channels = meta["channels"] + (2 if promote else 1)
        new_meta = dict(meta, alpha=meta["alpha"] or alpha_added, channels=channels,
                        estimatedDecodedBytes=meta["width"]*meta["height"]*channels*meta["bitDepth"]//8)
        if promote:
            new_meta["colorSpace"] = "rgb16" if meta["bitDepth"] == 16 else "srgb"
            new_meta["blobs"] = {key: value for key, value in meta["blobs"].items() if key != "icc-profile-data"}
    blocks = version.blocks.copy()
    left, top, _, _ = box
    if feather and (not authorized.all() or box != (0, 0, meta["width"], meta["height"])):
        padded = np.pad(authorized.astype(np.uint8), 1)
        weights = np.minimum(cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1] / feather, 1)
    else:
        weights = authorized.astype(np.float32)
    scan = (0, 0, meta["width"], meta["height"]) if new_meta is not meta else region.bounds
    for row, col in store.cells(scan):
        task.check()
        tile = store.box(meta, col, row)
        data = store.read(version, tile)
        if promote:
            rgb = np.repeat(data[..., :1], 3, axis=2)
            data = np.concatenate((rgb, data[..., 1:]), axis=2) if meta["alpha"] else rgb
        if alpha_added:
            data = np.concatenate((data, np.full((*data.shape[:2], 1), maximum, dtype=data.dtype)), axis=2)
        overlap = intersection(tile, region.bounds)
        if overlap:
            x, y, w, h = overlap
            original = data[y-tile[1]:y-tile[1]+h, x-tile[0]:x-tile[0]+w]
            weight = weights[y-top:y-top+h, x-left:x-left+w]
            changed = weight > 0
            predicted = target[y-top:y-top+h, x-left:x-left+w][changed] * maximum
            values = original[..., -1] if matte else original[..., :3]
            if matte:
                predicted = np.minimum(predicted, values[changed])
                blend = weight[changed]
            else:
                blend = weight[changed, None]
            values[changed] = np.rint((1-blend) * values[changed] + blend * predicted).astype(data.dtype)
        blocks[store.key(col, row)] = store.put(data, staged)
    return new_meta, blocks
