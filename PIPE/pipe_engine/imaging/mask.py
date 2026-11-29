"""Rasterize only the part of a region intersecting the current block."""

import numpy as np


def intersection(first, second):
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    x, y = max(ax, bx), max(ay, by)
    w, h = min(ax + aw, bx + bw) - x, min(ay + ah, by + bh) - y
    return (x, y, w, h) if w > 0 and h > 0 else None


def polygon_mask(points, box):
    x, y, w, h = box
    xs = np.arange(x, x + w, dtype=np.int64)[None, :]
    ys = np.arange(y, y + h, dtype=np.int64)[:, None]
    inside = np.zeros((h, w), dtype=bool)
    boundary = np.zeros_like(inside)
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        side = (bx - ax) * (ys - ay) - (by - ay) * (xs - ax)
        boundary |= ((side == 0) & (min(ax, bx) <= xs) & (xs <= max(ax, bx))
                     & (min(ay, by) <= ys) & (ys <= max(ay, by)))
        if ay != by:
            inside ^= ((ys >= min(ay, by)) & (ys < max(ay, by))
                       & ((side > 0) if by > ay else (side < 0)))
    return inside | boundary
