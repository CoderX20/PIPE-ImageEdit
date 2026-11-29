"""Immutable disk blocks and bounded reads in original image coordinates."""

from collections import OrderedDict
import hashlib
import itertools
import os
from pathlib import Path
from threading import Lock

import numpy as np

from pipe_engine.core.errors import EngineError


class BlockStore:
    def __init__(self, root, tile_size, budget, cache_budget, existing=False):
        self.root = Path(root)
        self.root.mkdir(exist_ok=existing)
        self.size = tile_size
        self.budget = budget
        self.used = sum(path.stat().st_size for path in self.root.iterdir()) if existing else 0
        self.cache = OrderedDict()
        self.cache_budget = cache_budget
        self.cache_used = 0
        self.cache_lock = Lock()

    def box(self, meta, col, row):
        x, y = col * self.size, row * self.size
        return x, y, min(self.size, meta["width"] - x), min(self.size, meta["height"] - y)

    def cells(self, box):
        x, y, w, h = box
        return itertools.product(range(y // self.size, (y + h - 1) // self.size + 1),
                                 range(x // self.size, (x + w - 1) // self.size + 1))

    @staticmethod
    def key(col, row):
        return f"{col},{row}"

    def put(self, pixels, staged):
        pixels = np.ascontiguousarray(pixels)
        payload = memoryview(pixels).cast("B")
        digest = hashlib.sha256(repr((pixels.shape, pixels.dtype.str)).encode())
        digest.update(payload)
        name = digest.hexdigest()
        path = self.root / name
        if not path.exists():
            if self.used + len(payload) > self.budget:
                raise EngineError("RESOURCE_EXHAUSTED", "Block storage budget exceeded")
            staged.add(name)
            with path.open("xb") as file:
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            self.used += len(payload)
        return name

    def discard(self, names):
        for name in names:
            with self.cache_lock:
                cached = self.cache.pop(name, None)
                if cached is not None:
                    self.cache_used -= len(cached)
            path = self.root / name
            if path.exists():
                path.unlink()
        self.used = sum(path.stat().st_size for path in self.root.iterdir())

    def block(self, name, cache):
        path = self.root / name
        if not cache or not self.cache_budget:
            return path.read_bytes()
        with self.cache_lock:
            payload = self.cache.get(name)
            if payload is not None:
                self.cache.move_to_end(name)
                return payload
            payload = path.read_bytes()
            if len(payload) <= self.cache_budget:
                while self.cache_used + len(payload) > self.cache_budget:
                    _, expired = self.cache.popitem(last=False)
                    self.cache_used -= len(expired)
                self.cache[name] = payload
                self.cache_used += len(payload)
            return payload

    def read(self, version, box, cache=True):
        meta = version.meta
        x, y, w, h = box
        out = np.empty((h, w, meta["channels"]), dtype=meta["dtype"])
        for row, col in self.cells(box):
            tx, ty, tw, th = self.box(meta, col, row)
            name = version.blocks[self.key(col, row)]
            block = np.frombuffer(self.block(name, cache), dtype=out.dtype).reshape(th, tw, -1)
            left, right = max(tx, x), min(tx + tw, x + w)
            top, bottom = max(ty, y), min(ty + th, y + h)
            out[top-y:bottom-y, left-x:right-x] = block[top-ty:bottom-ty, left-tx:right-tx]
        return out
