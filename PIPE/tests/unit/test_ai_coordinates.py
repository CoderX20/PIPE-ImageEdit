from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from pipe_engine.core.errors import EngineError
from pipe_engine.imaging.compositor import apply, map_result, prepare
from pipe_engine.imaging.mask import polygon_mask
from pipe_engine.imaging.region import parse_region
from pipe_engine.imaging.storage import BlockStore
from pipe_engine.inference.manager import pad_input
from pipe_engine.inference.backends import sd_cpp


def texture():
    noise = np.random.default_rng(2026).random((192, 224, 3), dtype=np.float32)
    return cv2.GaussianBlur(noise, (5, 5), 1)


def concave_mask():
    points = ((40, 38), (181, 38), (181, 151), (140, 151),
              (140, 75), (83, 75), (83, 151), (40, 151))
    return polygon_mask(points, (0, 0, 224, 192))


def test_padding_preserves_every_source_coordinate():
    source = texture()[:183, :201]
    padded, crop = pad_input(source, (208, 192))
    assert padded.shape == (192, 208, 3)
    np.testing.assert_array_equal(padded[crop], source)


def test_concave_selection_accepts_native_coordinates():
    source = texture()
    mask = concave_mask()
    predicted = source.copy()
    predicted[mask] *= [0.6, 1.0, 0.7]
    actual = map_result(predicted, source, mask, "auto", False, False)
    np.testing.assert_array_equal(actual, predicted)


def test_alignment_does_not_ignore_a_redrawn_concave_notch():
    source = texture()
    mask = concave_mask()
    predicted = source.copy()
    predicted[78:147, 87:137] = source[10:79, 87:137]
    with pytest.raises(EngineError, match="local image geometry") as error:
        map_result(predicted, source, mask, "auto", False, False)
    assert error.value.code == "AI_ALIGNMENT_FAILED"


def test_small_translation_recovers_native_coordinates():
    source = texture()
    mask = concave_mask()
    transform = np.float32([[1, 0, 2], [0, 1, -1]])
    predicted = cv2.warpAffine(source, transform, (source.shape[1], source.shape[0]))
    actual = map_result(predicted, source, mask, "auto", False, False)
    np.testing.assert_allclose(actual[mask], source[mask], atol=0.025)


def test_compositor_rejects_if_unpadded_size_is_wrong():
    source = texture()
    with pytest.raises(EngineError, match="native source region"):
        map_result(source[:-1], source, concave_mask(), "none", False, False)


@pytest.mark.parametrize("bits, has_alpha", [(8, False), (16, True)])
@pytest.mark.parametrize("matte", [False, True])
def test_grayscale_composition_preserves_unselected_pixels(tmp_path, bits, has_alpha, matte):
    dtype = f"uint{bits}"
    color_space = "b-w" if bits == 8 else "grey16"
    maximum = 2**bits - 1
    gray = np.array([[0, maximum // 2, maximum, 10]], dtype=dtype)
    original_alpha = np.full_like(gray, maximum - 1 if has_alpha else maximum)
    pixels = np.stack([gray, original_alpha], axis=2) if has_alpha else gray[..., None]
    meta = dict(width=4, height=1, channels=pixels.shape[2], colorSpace=color_space,
                bitDepth=bits, dtype=dtype, alpha=has_alpha, blobs={})
    store = BlockStore(tmp_path / "blocks", 2, 1024, 0)
    original = SimpleNamespace(meta=meta, blocks={
        "0,0": store.put(pixels[:, :2], set()), "1,0": store.put(pixels[:, 2:], set())})
    region = parse_region(dict(type="rectangle", x=1, y=0, width=1, height=1), 4, 1)
    box, source, mask, feather, _, _ = prepare(original, store, region, {"contextPadding": 0}, "onnx")
    np.testing.assert_allclose(source, np.full((1, 1, 3), gray[0, 1] / maximum))

    target = np.zeros((1, 1)) if matte else np.array([[[1, 0, 1]]])
    info, blocks = apply(original, store, region, box, mask, target, feather, matte,
                         set(), SimpleNamespace(check=lambda: None))
    result = store.read(SimpleNamespace(meta=info, blocks=blocks), (0, 0, 4, 1))
    if matte:
        assert info["colorSpace"] == color_space
        np.testing.assert_array_equal(result[..., 0], gray)
        original_alpha[0, 1] = 0
    else:
        assert info["colorSpace"] == ("srgb" if bits == 8 else "rgb16")
        expected = np.repeat(gray[..., None], 3, axis=2)
        expected[0, 1] = [maximum, 0, maximum]
        np.testing.assert_array_equal(result[..., :3], expected)
    if matte or has_alpha:
        np.testing.assert_array_equal(result[..., -1], original_alpha)
    np.testing.assert_array_equal(store.read(original, (0, 0, 4, 1)), pixels)

@pytest.mark.parametrize("region, options, expected", [
    (dict(type="rectangle", x=50, y=50, width=100, height=50), {}, (34, 34, 132, 82)),
    (dict(type="rectangle", x=50, y=50, width=100, height=50),
     dict(contextPadding=14, contextPaddingUnit="percent"), (36, 43, 128, 64)),
    (dict(type="rectangle", x=0, y=0, width=51, height=29),
     dict(contextPadding=2.5, contextPaddingUnit="percent"), (0, 0, 53, 30)),
    (dict(type="polygon", points=[[5, 5], [33, 5], [5, 23]]),
     dict(contextPadding=0), (5, 5, 29, 19)),
    (dict(type="full"), dict(contextPadding=500), (0, 0, 240, 180)),
])
def test_context_box_preserves_authorized_region(region, options, expected):
    meta = dict(width=240, height=180, dtype="uint8", colorSpace="srgb",
                channels=3, alpha=False, bitDepth=8)
    store = SimpleNamespace(read=lambda version, box: np.zeros((box[3], box[2], 3), dtype=np.uint8))
    selection = parse_region(region, meta["width"], meta["height"])
    box, _, mask, _, alignment, _ = prepare(SimpleNamespace(meta=meta), store, selection, options, "stable-diffusion.cpp")
    assert box == expected
    x, y, w, h = cv2.boundingRect(mask.astype(np.uint8))
    assert (x + box[0], y + box[1], w, h) == selection.bounds
    assert alignment == "auto"


def test_direct_composition_bypasses_ecc_but_still_checks_pixels(monkeypatch):
    def unexpected_ecc(*args):
        pytest.fail("Direct mapping must not run ECC")

    monkeypatch.setattr(cv2, "findTransformECC", unexpected_ecc)
    source = texture()
    predicted = 1 - source
    np.testing.assert_array_equal(map_result(predicted, source, concave_mask(), "none", False, False), predicted)
    predicted[0, 0] = np.nan
    with pytest.raises(EngineError, match="Invalid generated pixels"):
        map_result(predicted, source, concave_mask(), "none", False, False)


def test_zero_padding_local_rectangle_does_not_silently_bypass_auto_alignment():
    source = texture()
    mask = np.ones(source.shape[:2], dtype=bool)
    with pytest.raises(EngineError) as error:
        map_result(source, source, mask, "auto", False, False)
    assert error.value.details["reason"] == "insufficient_context"
    np.testing.assert_array_equal(
        map_result(source, source, mask, "auto", False, False, whole_image=True), source)


@pytest.mark.parametrize("region_spec", [
    dict(type="rectangle", x=40, y=38, width=140, height=112),
    dict(type="polygon", points=[[40, 38], [181, 38], [181, 151], [90, 110], [40, 151]]),
])
@pytest.mark.parametrize("preserve_style", [True, False])
@pytest.mark.parametrize("enable_ecc", [True, False])
@pytest.mark.parametrize("enable_feather", [True, False])
def test_ai_edit_switches_are_independent(tmp_path, monkeypatch, region_spec,
                                          preserve_style, enable_ecc, enable_feather):
    arguments = []
    output = tmp_path / "output.png"

    def start(args, **kwargs):
        arguments.extend(args)
        output.touch()
        return SimpleNamespace(child=SimpleNamespace(poll=lambda: 0, returncode=0), finish=lambda: None)

    monkeypatch.setattr(sd_cpp, "ProcessTree", start)
    task = SimpleNamespace(check=lambda: None, attach=lambda *_: None, detach=lambda *_: None)
    model = SimpleNamespace(profile="flux2-klein", options={}, adapters=(),
                            files={role: Path(role) for role in ("executable", "diffusionModel", "textEncoder", "vae")})
    reference = tmp_path / "reference.png"
    sd_cpp.infer(model, reference, output, None, "Make it blue",
                 dict(width=224, height=192, steps=4, seed=42), task, preserve_style=preserve_style)
    prompt = arguments[arguments.index("-p") + 1]
    expected = f"Make it blue\n\n{sd_cpp.FIDELITY_INSTRUCTION}" if preserve_style else "Make it blue"
    assert prompt == expected
    assert arguments[arguments.index("-r") + 1] == str(reference)

    original_pixels = np.rint(texture() * 255).astype(np.uint8)
    meta = dict(width=224, height=192, dtype="uint8", colorSpace="srgb", channels=3, alpha=False, bitDepth=8)
    store = BlockStore(tmp_path / "blocks", 256, 1024 * 1024, 0)
    original = SimpleNamespace(meta=meta, blocks={"0,0": store.put(original_pixels, set())})
    region = parse_region(region_spec, 224, 192)
    box, source, mask, feather, alignment, _ = prepare(
        original, store, region, dict(contextPadding=32, featherRadius=4, enableFeather=enable_feather,
                                      alignment="auto" if enable_ecc else "none"),
        "stable-diffusion.cpp")
    assert alignment == ("auto" if enable_ecc else "none")
    assert feather == (4 if enable_feather else 0)
    prediction = source.copy()
    prediction[mask] = 1
    target = map_result(prediction, source, mask, alignment, False, False)
    _, blocks = apply(original, store, region, box, mask, target, feather, False, set(), task)
    result = store.read(SimpleNamespace(meta=meta, blocks=blocks), (0, 0, 224, 192))
    x, y, width, height = box
    authorized = np.zeros((192, 224), dtype=bool)
    authorized[y:y+height, x:x+width] = mask
    np.testing.assert_array_equal(result[~authorized], original_pixels[~authorized])
    assert (result[authorized] == 255).all() == (not enable_feather)
