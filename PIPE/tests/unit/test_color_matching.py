"""Regression coverage for color fitting, mask protection and bounded application."""

import numpy as np
import pytest

from pipe_engine.algorithms.color_matching import SCHEMAS, capture, histogram, robust, selection
from pipe_engine.algorithms.base import validate
from pipe_engine.algorithms.registry import execute
from pipe_engine.core.errors import EngineError
from pipe_engine.imaging.region import parse_region
from pipe_engine.imaging.snapshot import Version
from pipe_engine.imaging.storage import BlockStore


class Task:
    def check(self):
        pass

    def phase(self, *args):
        pass

    def progress(self, *args):
        pass


def fixture_store(path, pixels, tile):
    height, width, channels = pixels.shape
    bits = pixels.dtype.itemsize * 8
    mono = channels < 3
    space = ("grey16" if bits == 16 else "b-w") if mono else ("rgb16" if bits == 16 else "srgb")
    meta = dict(width=width, height=height, channels=channels, dtype=pixels.dtype.name,
                bitDepth=bits, colorSpace=space, alpha=channels in (2, 4))
    store = BlockStore(path, tile, 30_000_000, 0)
    blocks = {}
    for row, col in store.cells((0, 0, width, height)):
        x, y, w, h = store.box(meta, col, row)
        blocks[store.key(col, row)] = store.put(pixels[y:y+h, x:x+w], set())
    return store, Version(1, meta, blocks)


@pytest.mark.parametrize("operation,channels,dtype", [
    ("color_lab_match", 4, np.uint16),
    ("color_statistics_match", 3, np.uint8),
    ("color_histogram_match", 1, np.uint16),
])
def test_surroundings_preserves_mask_and_improves_error(tmp_path, operation, channels, dtype):
    shape = (96, 120)
    region = parse_region(dict(type="polygon", points=[[0, 20], [78, 9], [99, 64], [5, 80]]), 120, 96)
    box = (0, 0, 120, 96)
    mask = selection(region, box)
    maximum = np.iinfo(dtype).max
    rng = np.random.default_rng(18)
    true = rng.uniform(.13, .51, (*shape, channels))
    if channels == 4:
        true[..., 3] = .8
        true[24, 21, 3] = 0
    pixels = true.copy()
    color = 3 if channels == 4 else channels
    pixels[mask, :color] = pixels[mask, :color] * .7 + .02
    native = np.rint(pixels * maximum).astype(dtype)
    outputs = []
    for tile in (32, 57):
        store, source = fixture_store(tmp_path / str(tile), native, tile)
        meta, blocks = execute(operation, source, region, {"featherPixels": 8}, store, set(), Task())
        out = store.read(Version(2, meta, blocks), box)
        assert out.dtype == native.dtype and out.shape == native.shape
        np.testing.assert_array_equal(out[~mask], native[~mask])
        if channels == 4:
            np.testing.assert_array_equal(out[..., 3], native[..., 3])
            np.testing.assert_array_equal(out[24, 21], native[24, 21])
        old = np.abs(pixels[mask, :color] - true[mask, :color]).mean()
        new = np.abs(out[mask, :color] / maximum - true[mask, :color]).mean()
        assert new < old * .5, (operation, old, new)
        outputs.append(out)
    np.testing.assert_array_equal(*outputs)


def test_robust_transform_outliers_inverted_geometry_and_coverage():
    rng = np.random.default_rng(3)
    source = rng.uniform(.08, .65, 2000)
    reference = source * 1.18 + .085
    reference[::7] = rng.uniform(0, 1, len(reference[::7]))
    groups = np.arange(len(source)) % 16
    p = validate(SCHEMAS["color_robust_linear"], {})
    assert robust(source, reference, groups, p) == pytest.approx((1.18, .085), abs=.02)
    with pytest.raises(EngineError):
        robust(source, 1-source, groups, p)
    with pytest.raises(EngineError, match="coverage"):
        robust(source, reference, np.zeros(len(source), int), p)
    pixels = rng.uniform(.08, .65, (96, 96, 3)).astype(np.float32)
    mask = np.zeros(pixels.shape[:2], bool)
    mask[30:70, 30:70] = True
    assert capture(pixels, 1-pixels, mask, None, None) is None
    coverage = np.ones(mask.shape, np.float32)
    coverage[:, :8] = 0
    pairs = capture(pixels, pixels * .7 + .03, mask, coverage, None)
    assert len(pairs["groups"]) == 96 * 88 - 40**2


def test_histogram_limits_noise_when_ink_and_paper_proportions_differ():
    rng = np.random.default_rng(35)
    src = np.r_[rng.normal(.15, .025, 130), rng.normal(.66, .015, 870)]
    ref = np.r_[rng.normal(.22, .025, 250), rng.normal(.84, .015, 750)]
    bins, displacement = histogram(src, ref, 256)
    paper = np.linspace(.62, .70, 100)
    corrected = paper + np.interp(paper, bins, displacement)
    assert corrected.min() > .75
    assert np.diff(corrected).max() <= np.diff(paper).max() * 1.75 + 1e-9


def test_no_change_and_invalid_requests(tmp_path):
    pixels = np.full((24, 24, 3), 55, np.uint8)
    store, source = fixture_store(tmp_path / "blocks", pixels, 32)
    region = parse_region(None, 24, 24)
    op = "color_lab_match"
    args = store, set(), Task()
    assert execute(op, source, region, {"strength": 0}, *args)[1] == source.blocks
    assert execute(op, source, region, dict(lStrength=0, aStrength=0, bStrength=0), *args)[1] == source.blocks
    with pytest.raises(EngineError, match="No surrounding"):
        execute(op, source, region, {}, *args)
    with pytest.raises(EngineError, match="referencePadding"):
        execute(op, source, region, dict(referenceMode="ai_context", referencePadding=32), *args)
    for parameters in ({"bins": 100}, {"bins": 128.0}, {"bins": True}, {"strength": float("nan")}, {"strenght": 1}):
        with pytest.raises(EngineError):
            execute("color_histogram_match", source, region, parameters, *args)
    tiny = parse_region(dict(type="rectangle", x=0, y=0, width=2, height=2), 24, 24)
    with pytest.raises(EngineError, match="Insufficient"):
        execute(op, source, tiny, {}, *args)
