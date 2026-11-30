"""Inspect local weight headers without loading tensors or running serializers."""

import hashlib
import json
import math
import re
import struct

from pipe_engine.inference.manifest import bad, builtin_files

LIMIT = 32 * 1024 * 1024
TYPE_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
SAFETENSOR_SIZES = {
    "BOOL": 1, "U8": 1, "I8": 1, "F8_E4M3": 1, "F8_E5M2": 1, "F8_E8M0": 1,
    "U16": 2, "I16": 2, "F16": 2, "BF16": 2, "U32": 4, "I32": 4, "F32": 4,
    "U64": 8, "I64": 8, "F64": 8,
}


def gguf_shapes(path, architecture=None):
    with path.open("rb") as stream:
        size = path.stat().st_size
        limit = min(size, LIMIT)

        def read(length, retain=True):
            if length > limit - stream.tell():
                raise ValueError("Invalid GGUF header length")
            if retain:
                return stream.read(length)
            stream.seek(length, 1)

        def number(fmt):
            return struct.unpack(fmt, read(struct.calcsize(fmt)))[0]

        def string(retain=False):
            return read(number("<Q"), retain)

        def skip(kind):
            if kind == 8:
                string()
            elif kind in TYPE_SIZES:
                read(TYPE_SIZES[kind], False)
            else:
                raise ValueError("Invalid GGUF metadata type")

        if read(4) != b"GGUF" or number("<I") not in (2, 3):
            raise ValueError("Unsupported GGUF header")
        count, metadata = number("<Q"), number("<Q")
        if not 0 < count <= 100000 or metadata > 100000:
            raise ValueError("Invalid GGUF tensor or metadata count")
        for _ in range(metadata):
            key = string(architecture is not None)
            kind = number("<I")
            if key == b"general.architecture" and kind == 8:
                architecture.append(string(True).decode("utf-8"))
                continue
            if kind == 9:
                kind, length = number("<I"), number("<Q")
                if kind == 8 and length <= (limit - stream.tell()) // 8:
                    for _ in range(length):
                        string()
                elif kind in TYPE_SIZES:
                    read(length * TYPE_SIZES[kind], False)
                else:
                    raise ValueError("Invalid GGUF array")
            else:
                skip(kind)
        shapes = {}
        max_offset = 0
        for _ in range(count):
            name = string(True).decode("utf-8")
            axes = number("<I")
            if not 1 <= axes <= 4:
                raise ValueError("Invalid GGUF tensor dimensions")
            shapes[name] = tuple(reversed([number("<Q") for _ in range(axes)]))
            number("<I")
            max_offset = max(max_offset, number("<Q"))
        if len(shapes) != count or stream.tell() + max_offset >= size:
            raise ValueError("Truncated GGUF tensor data")
        return shapes


def safetensors_shapes(path):
    with path.open("rb") as stream:
        length = struct.unpack("<Q", stream.read(8))[0]
        total = path.stat().st_size - 8 - length
        if not 2 <= length <= LIMIT or total <= 0:
            raise ValueError("Invalid safetensors header length")
        header = json.loads(stream.read(length))
    if not isinstance(header, dict):
        raise ValueError("Invalid safetensors header")
    shapes = {}
    spans = []
    for name, tensor in header.items():
        if name == "__metadata__":
            continue
        start, end = tensor["data_offsets"]
        if type(start) is not int or type(end) is not int or not 0 <= start <= end <= total:
            raise ValueError("Invalid safetensors offset")
        shape = tuple(tensor["shape"])
        if (any(type(axis) is not int or axis < 0 for axis in shape)
                or math.prod(shape) * SAFETENSOR_SIZES[tensor["dtype"]] != end - start):
            raise ValueError("Invalid safetensors tensor size")
        shapes[name] = shape
        spans.append((start, end))
    end = 0
    for start, following in sorted(spans):
        if start != end:
            raise ValueError("Noncontiguous safetensors data")
        end = following
    if not shapes or end != total:
        raise ValueError("Missing safetensors data")
    return shapes


def checkpoint_shapes(path, architecture=None):
    if path.suffix.lower() not in (".gguf", ".safetensors"):
        raise bad("Choose a GGUF or safetensors image generation checkpoint")
    try:
        return gguf_shapes(path, architecture) if path.suffix.lower() == ".gguf" else safetensors_shapes(path)
    except (ValueError, TypeError, AttributeError, KeyError, struct.error) as error:
        raise bad(f"Invalid model weight header: {error}") from error

def diffusion_shapes(path):
    shapes = checkpoint_shapes(path)
    for prefix in ("model.diffusion_model.", "diffusion_model."):
        shapes = {name.removeprefix(prefix): shape for name, shape in shapes.items()}
    return shapes


def klein_variant(shapes):
    for variant, width, text, last_double, last_single in (
        ("4b", 3072, 7680, 4, 19), ("9b", 4096, 12288, 7, 23),
    ):
        if (shapes.get("img_in.weight") == (width, 128) and shapes.get("txt_in.weight") == (width, text)
                and f"double_blocks.{last_double}.img_attn.qkv.weight" in shapes
                and f"single_blocks.{last_single}.linear1.weight" in shapes):
            return variant
    return None


def validate_klein(files, variant):
    actual = klein_variant(diffusion_shapes(files["diffusionModel"]))
    if actual is None or (variant is not None and variant != actual):
        raise bad("FLUX.2 Klein diffusion weights do not match the declared 4B or 9B variant")
    architecture = []
    encoder = checkpoint_shapes(files["textEncoder"], architecture)
    embedding = encoder.get("token_embd.weight", encoder.get("model.embed_tokens.weight"))
    attention = encoder.get("blk.0.attn_q.weight", encoder.get("model.layers.0.self_attn.q_proj.weight"))
    width = 2560 if actual == "4b" else 4096
    if (not embedding or embedding != (151936, width) or attention != (4096, width)
            or (files["textEncoder"].suffix.lower() == ".gguf" and architecture != ["qwen3"])
            or any(name.startswith(("visual.", "model.visual.", "model.language_model.")) for name in encoder)):
        raise bad(f"FLUX.2 Klein {actual.upper()} requires a compatible Qwen3 {'4B' if actual == '4b' else '8B'} text encoder")
    vae = checkpoint_shapes(files["vae"])
    if (vae.get("decoder.conv_in.weight") != (512, 32, 3, 3)
            or vae.get("encoder.conv_out.weight") != (64, 512, 3, 3)):
        raise bad("FLUX.2 Klein requires a compatible FLUX.2 VAE")
    return actual


def validate_lora(path, diffusion):
    shapes = checkpoint_shapes(path)
    pairs = ((".lora_down.weight", ".lora_up.weight"), (".lora_A.weight", ".lora_B.weight"))
    targets = {}
    for name, shape in diffusion.items():
        if name.endswith(".weight"):
            key = name.removesuffix(".weight")
            targets[key] = shape
            targets["lora_unet_" + key.replace(".", "_")] = shape
    found = False
    for down_suffix, up_suffix in pairs:
        for name, down in shapes.items():
            if not name.endswith(down_suffix):
                continue
            found = True
            key = name.removesuffix(down_suffix)
            up = shapes.get(key + up_suffix, ())
            if len(down) != 2 or len(up) != 2 or down[0] <= 0 or down[0] != up[1]:
                raise bad(f"Invalid LoRA tensor pair: {key}")
            target = targets.get(key.removeprefix("model.diffusion_model.").removeprefix("diffusion_model."))
            if target is not None and target != (up[0], down[1]):
                raise bad(f"LoRA tensor does not match the base model: {key}")
    if not found:
        raise bad("Expected LoRA tensor pairs in the adapter")


def inspect(path, root):
    identifier = file_id(path)
    if path.suffix.lower() == ".onnx":
        return dict(id=identifier, displayName=path.stem, backend="onnx", format="onnx",
                    architecture="onnx", profile="rgb", files={"model": str(path)})
    shapes = diffusion_shapes(path)
    variant = klein_variant(shapes)
    if variant:
        files = builtin_files(root)
        files["diffusionModel"] = path
        if variant == "9b":
            files.pop("textEncoder")
        adjacent_vae = path.parent / "flux2-vae.safetensors"
        if adjacent_vae.is_file():
            files["vae"] = adjacent_vae
        profile = "flux2-klein"
        defaults = {"steps": 4, "guidanceScale": 1.0, "sampler": "euler"}
    elif ("input_blocks.0.0.weight" in shapes and "out.2.weight" in shapes
          and any(name.startswith("first_stage_model.decoder.") for name in shapes)
          and any(name.startswith(("cond_stage_model.", "conditioner.embedders.")) for name in shapes)):
        files = {"executable": builtin_files(root)["executable"], "model": path}
        profile = "inpaint" if shapes["input_blocks.0.0.weight"][1:2] == (9,) else "img2img"
        defaults = {"steps": 20, "guidanceScale": 7.0, "strength": 0.6}
    else:
        raise bad("Unsupported checkpoint; choose a FLUX.2 Klein 4B/9B diffusion model or a complete Stable Diffusion checkpoint")
    description = dict(id=identifier, displayName=path.stem, backend="stable-diffusion.cpp",
                format=path.suffix.lower()[1:], architecture=profile, defaults=defaults,
                files={key: str(file) for key, file in files.items()})
    if variant:
        description["variant"] = variant
    return description


def file_id(path):
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", path.stem).strip("-._")[:58] or "model"
    digest = hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest()[:12]
    return f"{label}-{digest}"
