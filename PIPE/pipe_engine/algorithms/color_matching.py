"""Fit color mappings on bounded reference samples and apply them in image coordinates."""

import math

import cv2
import numpy as np

from pipe_engine.algorithms.base import choice, number
from pipe_engine.core.errors import invalid
from pipe_engine.imaging.mask import intersection, polygon_mask

MIN_SAMPLES = 64
MAX_SAMPLES = 65536
MIN_CORRELATION = 0.75
MAX_RESIDUAL = 0.06
MAX_CLIPPED_INCREASE = 0.20
HISTOGRAM_GAIN_LIMIT = 1.75

_COMMON = dict(strength=number(1., 0, 1), referenceMode=choice("surroundings", "surroundings", "ai_context"),
               referenceId=dict(type="string", pattern="^[0-9a-f]{32}$"),
               referencePadding=number(32, 1, 512, "integer"),
               featherPixels=number(8, 0, 128, "integer"))
_GAIN = dict(maxGain=number(2., 1, 4))
SCHEMAS = {
    "color_lab_match": dict(_COMMON, **_GAIN,
                            **{key: number(1., 0, 1) for key in ("lStrength", "aStrength", "bStrength")}),
    "color_statistics_match": dict(_COMMON, **_GAIN, meanStrength=number(1., 0, 1),
                                   stdStrength=number(.8, 0, 1), channelMode=choice("rgb", "rgb", "l")),
    "color_robust_linear": dict({k: v for k, v in _COMMON.items() if k != "referencePadding"}, **_GAIN,
                                referenceMode=choice("ai_context", "ai_context"),
                                outlierSigma=number(2.5, 1, 5), maxIterations=number(50, 1, 100, "integer"),
                                channelMode=choice("rgb", "rgb", "l")),
    "color_histogram_match": dict(_COMMON, bins=dict(number(256, 64, 512, "integer"), enum=[64, 128, 256, 512]),
                                  channelMode=choice("l", "l", "rgb"), matchStrength=number(1., 0, 1)),
}


def selection(region, box):
    if region.kind == "polygon":
        return polygon_mask(region.points, box)
    x, y, w, h = box
    mask = np.zeros((h, w), dtype=bool)
    overlap = intersection(region.bounds, box)
    if overlap:
        left, top, width, height = overlap
        mask[top-y:top-y+height, left-x:left-x+width] = True
    return mask


def expand(box, radius):
    x, y, w, h = box
    return x-radius, y-radius, w+2*radius, h+2*radius


def distances(region, box, radius):
    x, y, w, h = box
    if region.kind != "polygon":
        left, top, width, height = region.bounds
        xs, ys = np.arange(x, x+w), np.arange(y, y+h)
        dx = np.minimum(xs-left+1, left+width-xs)
        dy = np.minimum(ys-top+1, top+height-ys)
        return np.minimum(dx[None, :], dy[:, None]).astype(np.float32)
    padded = selection(region, expand(box, radius)).astype(np.uint8)
    return cv2.distanceTransform(padded, cv2.DIST_L2, 5)[radius:radius+h, radius:radius+w]


def surroundings(source, store, region, padding, channels, maximum, task):
    area = intersection(expand(region.bounds, padding), (0, 0, source.meta["width"], source.meta["height"]))
    if region.bounds == area and region.kind != "polygon":
        raise invalid("No surrounding pixels. Select a smaller area or use valid AI context or basic color adjustment.")
    left, top, width, height = area
    stride = max(1, math.ceil(math.sqrt(width * height / MAX_SAMPLES)))
    step_x = max(stride, math.ceil(width / MAX_SAMPLES))
    nx = math.ceil(width / step_x)
    step_y = max(stride, math.ceil(height / (MAX_SAMPLES // nx)))
    ny = math.ceil(height / step_y)
    # Store samples in global grid order so tile dimensions do not change the holdout.
    samples = np.empty((ny, nx, channels), dtype=source.meta["dtype"])
    inside = np.zeros((ny, nx), dtype=bool)
    boundary = np.zeros_like(inside)
    outside = np.zeros_like(inside)
    band = min(padding, 32)
    for row, col in store.cells(area):
        task.check()
        box = intersection(area, store.box(source.meta, col, row))
        x, y, w, h = box
        yi = np.arange((top-y) % step_y, h, step_y)
        xi = np.arange((left-x) % step_x, w, step_x)
        if not len(yi) or not len(xi):
            continue
        grid = np.ix_(yi, xi)
        dest = np.ix_((y+yi-top)//step_y, (x+xi-left)//step_x)
        pixels = store.read(source, box)[grid]
        valid = pixels[:, :, -1] > 0 if source.meta["alpha"] else np.ones(pixels.shape[:2], bool)
        mask = selection(region, box)[grid]
        edge = distances(region, box, band + 1)[grid] <= band
        samples[dest] = pixels[..., :channels]
        inside[dest] = valid & mask
        boundary[dest] = valid & mask & edge
        outside[dest] = valid & ~mask
    ref = samples[outside]
    target = samples[boundary]
    strategy = "inside_boundary"
    if len(target) < MIN_SAMPLES:
        target = samples[inside]
        strategy = "whole_selection"
    if min(len(target), len(ref)) < MIN_SAMPLES:
        raise invalid("Insufficient valid target or surrounding pixels. Try a larger selection or reference distance.")
    task.phase("statistics", f"Reference sampling: {strategy}")
    return target[:MAX_SAMPLES].astype(np.float32) / maximum, ref[:MAX_SAMPLES].astype(np.float32) / maximum


def capture(original, generated, mask, coverage, alpha):
    """Take a deterministic grid from valid AI context, plus local coverage groups."""
    height, width = mask.shape
    step = max(1, math.ceil(math.sqrt(height * width / MAX_SAMPLES)))
    ys, xs = np.arange(0, height, step), np.arange(0, width, step)
    grid = np.ix_(ys, xs)
    valid = ~mask[grid]
    if coverage is not None:
        valid &= coverage[grid] >= 1
    if alpha is not None:
        valid &= alpha[grid] > 0
    groups = (ys[:, None] * 4 // height) * 4 + xs[None, :] * 4 // width
    if np.count_nonzero(valid) < MIN_SAMPLES:
        return None
    src, ref, groups = generated[grid][valid], original[grid][valid], groups[valid]
    keep = np.ones(len(src), bool)
    for group in np.unique(groups):
        members = groups == group
        x, y = src[members].mean(axis=1), ref[members].mean(axis=1)
        if len(x) < 8:
            keep[members] = False
            continue
        xc, yc = x-x.mean(), y-y.mean()
        norms = np.linalg.norm(xc) * np.linalg.norm(yc)
        if max(x.std(), y.std()) >= .015 and (
                norms <= 1e-6 or np.dot(xc, yc) < MIN_CORRELATION * norms):
            keep[members] = False
    if keep.sum() < MIN_SAMPLES or keep.mean() < .60:
        return None
    return dict(generated=src[keep][:MAX_SAMPLES], original=ref[keep][:MAX_SAMPLES],
                groups=groups[keep][:MAX_SAMPLES])


def moments(src, ref, mean_strength, std_strength, max_gain):
    ms, mr = src.mean(0), ref.mean(0)
    ss, sr = src.std(0), ref.std(0)
    ratio = np.divide(sr, ss, out=np.ones_like(ss), where=ss > 1e-5)
    gain = 1 + std_strength * (np.clip(ratio, 1 / max_gain, max_gain) - 1)
    return gain, ms + mean_strength * (mr - ms) - gain * ms


def reliable_groups(groups, keep):
    return np.count_nonzero(np.bincount(groups[keep], minlength=16) >= 8) >= 2


def robust(x, y, groups, p):
    x, y = x.astype(np.float64), y.astype(np.float64)
    if len(x) < MIN_SAMPLES or not reliable_groups(groups, np.ones(len(x), bool)):
        raise invalid("AI context has insufficient spatial coverage for robust fitting.")
    keep = np.ones(len(x), bool)
    a, b = 1., float(np.median(y-x))
    for _ in range(p["maxIterations"]):
        residual = y - (a*x+b)
        center = np.median(residual)
        scale = max(1.4826*np.median(np.abs(residual-center)), .001)
        keep = np.abs(residual-center) <= p["outlierSigma"] * scale
        if keep.sum() < MIN_SAMPLES or keep.mean() < .60 or not reliable_groups(groups, keep):
            raise invalid("Unreliable AI context inliers.")
        xx, yy = x[keep], y[keep]
        if xx.std() < .003:
            if p["channelMode"] != "l" or yy.std() >= .006:
                raise invalid("AI context lacks texture. Try luminance mode or another matching algorithm.")
            slope = 1.
        else:
            xc, yc = xx-xx.mean(), yy-yy.mean()
            if np.dot(xc, yc) <= MIN_CORRELATION * np.linalg.norm(xc) * np.linalg.norm(yc):
                raise invalid("AI context pixels disagree geometrically or have changed content.")
            slope = float(np.clip(np.dot(xc, yc) / np.dot(xc, xc), 1/p["maxGain"], p["maxGain"]))
        offset = float(np.median(yy-slope*xx))
        converged = abs(a-slope) + abs(b-offset) < 1e-5
        a, b = slope, offset
        if converged:
            break
    residual = np.abs(y - (a*x+b))
    good = residual <= MAX_RESIDUAL
    if good.mean() < .60 or not reliable_groups(groups, good) or np.median(residual[keep]) > MAX_RESIDUAL / 2:
        raise invalid("AI context residual is too large for robust fitting.")
    return a, b


def histogram(src, ref, bins):
    def distribution(values):
        counts, edges = np.histogram(values, bins=bins, range=(0, 1))
        active = counts > 0
        if active.sum() < 2:
            raise invalid("Reference or target histogram is too uniform.")
        return ((edges[1:]+edges[:-1])/2)[active], ((counts.cumsum()-counts/2)/counts.sum())[active]

    x, q = distribution(src)
    y, r = distribution(ref)
    mapped = x + np.clip(np.interp(q, r, y)-x, -.30, .30)
    # Different proportions of paper and ink can put adjacent source bins on
    # opposite sides of a large reference jump. Bound the local contrast and
    # anchor the resulting curve at the original median mapping.
    step = np.diff(x)
    increments = np.clip(np.diff(mapped), step / HISTOGRAM_GAIN_LIMIT, step * HISTOGRAM_GAIN_LIMIT)
    constrained = np.r_[0., np.cumsum(increments)]
    anchor = np.argmin(np.abs(q - .5))
    constrained += mapped[anchor] - constrained[anchor]
    return x, np.clip(constrained-x, -.30, .30)


def fit(operation, src, ref, groups, p):
    lab = operation == "color_lab_match" or p.get("channelMode") == "l"
    all_lab = operation == "color_lab_match"

    def space(rgb):
        if not lab or rgb.shape[-1] == 1:
            return rgb
        converted = cv2.cvtColor(rgb.reshape(-1, 1, 3), cv2.COLOR_RGB2Lab).reshape(rgb.shape)
        converted[..., 0] /= 100
        converted[..., 1:] /= 128
        return converted

    def active(values):
        return values[..., :1] if lab and not all_lab else values

    s, r = active(space(src)), active(space(ref))
    # Reserve a deterministic fifth of the samples for validation.
    train_s, train_r = np.arange(len(s)) % 5 != 0, np.arange(len(r)) % 5 != 0
    a, b = s[train_s], r[train_r]
    if operation == "color_robust_linear":
        gain, offset = np.array([robust(x, y, groups[train_s], p) for x, y in zip(a.T, b.T)]).T
        weights = 1.
    elif operation != "color_histogram_match":
        gain, offset = moments(a, b, p.get("meanStrength", 1.), p.get("stdStrength", 1.), p["maxGain"])
        weights = ([p["lStrength"], p["aStrength"], p["bStrength"]][:a.shape[-1]]
                   if all_lab else 1.)
    else:
        tables = [histogram(x, y, p["bins"]) for x, y in zip(a.T, b.T)]

    def correction(values):
        if operation == "color_histogram_match":
            delta = np.stack([np.interp(values[..., i], x, d) for i, (x, d) in enumerate(tables)], axis=-1)
            return values + p["matchStrength"] * delta
        return values + weights * (values * (gain - 1) + offset)

    def apply(rgb):
        work = space(rgb).copy()
        selected = active(work)
        selected[:] = correction(selected)
        if not lab or rgb.shape[-1] == 1:
            return work
        work[..., 0] = np.clip(work[..., 0], 0, 1) * 100
        work[..., 1:] *= 128
        return cv2.cvtColor(work.reshape(-1, 1, 3), cv2.COLOR_Lab2RGB).reshape(rgb.shape)

    sample, reference = s[~train_s], r[~train_r]
    mapped = sample + p["strength"] * (correction(sample) - sample)
    quantiles = [.1, .25, .5, .75, .9]
    q_ref = np.quantile(reference, quantiles, axis=0)
    before = np.abs(np.quantile(sample, quantiles, axis=0)-q_ref).mean()
    after = np.abs(np.quantile(mapped, quantiles, axis=0)-q_ref).mean()
    if groups is not None and operation == "color_robust_linear":
        before = np.median(np.abs(sample-reference))
        after = np.median(np.abs(mapped-reference))
    sample_rgb = src[~train_s]
    corrected = sample_rgb + p["strength"] * (apply(sample_rgb)-sample_rgb)
    clipped = np.mean((corrected <= 1e-5) | (corrected >= 1-1e-5))
    original_clipped = np.mean((sample_rgb <= 1e-5) | (sample_rgb >= 1-1e-5))
    if after > before * 1.20 + .025 or clipped - original_clipped > MAX_CLIPPED_INCREASE:
        raise invalid("Matching worsens the holdout reference or clips too many samples. Reduce the strength.")
    return apply


def execute(operation, source, store, region, parameters, p, reference, staged, task, channels, maximum):
    mode = p["referenceMode"]
    if mode == "surroundings" and "referenceId" in parameters:
        raise invalid("referenceId requires AI context.")
    if mode == "ai_context" and "referencePadding" in parameters:
        raise invalid("referencePadding applies only to surroundings.")
    controls = {"color_lab_match": ("lStrength", "aStrength", "bStrength")[:channels],
                "color_statistics_match": ("meanStrength", "stdStrength"),
                "color_histogram_match": ("matchStrength",)}.get(operation, ("strength",))
    if p["strength"] == 0 or not any(p[key] for key in controls):
        return source.meta, source.blocks
    groups = None
    if mode == "ai_context":
        if not reference:
            raise invalid("AI context is available only in the matching session, AI result version and selection.")
        with np.load(reference, allow_pickle=False) as samples:
            src, ref, groups = samples["generated"], samples["original"], samples["groups"]
        if len(src) < math.ceil(MIN_SAMPLES * 1.25) and operation == "color_robust_linear":
            raise invalid("Insufficient paired AI samples for fitting and validation.")
    else:
        src, ref = surroundings(source, store, region, p["referencePadding"], channels, maximum, task)
    mapping = fit(operation, src, ref, groups, p)
    blocks = source.blocks.copy()
    feather = p["featherPixels"]
    cells = list(store.cells(region.bounds))
    newly_clipped = total = 0
    for index, (row, col) in enumerate(cells, 1):
        task.check()
        tile = store.box(source.meta, col, row)
        box = intersection(tile, region.bounds)
        x, y, w, h = box
        tx, ty, _, _ = tile
        mask = selection(region, box)
        data = store.read(source, tile)
        target = data[y-ty:y-ty+h, x-tx:x-tx+w]
        if source.meta["alpha"]:
            mask &= target[..., -1] > 0
        if not mask.any():
            continue
        original = target[mask, :channels].astype(np.float32) / maximum
        weights = p["strength"]
        if feather:
            weights = weights * np.minimum(distances(region, box, feather)[mask, None] / feather, 1)
        corrected = mapping(original)
        values = original + weights * (corrected - original)
        newly_clipped += np.count_nonzero(((values <= 0) | (values >= 1)) & (original > 0) & (original < 1))
        total += original.size
        target[mask, :channels] = np.rint(np.clip(values, 0, 1) * maximum).astype(data.dtype)
        blocks[store.key(col, row)] = store.put(data, staged)
        task.progress(index / len(cells), "Applying color match")
    if total and newly_clipped / total > MAX_CLIPPED_INCREASE:
        raise invalid("Matching would saturate too many selected pixels. Reduce the strength.")
    return source.meta, blocks
