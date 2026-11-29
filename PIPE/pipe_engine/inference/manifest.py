"""Validation and local discovery for supported model manifests."""

from dataclasses import dataclass
from pathlib import Path
import math
import re

from pipe_engine.core.config import read_object
from pipe_engine.core.errors import EngineError

ONNX_CAPS = {"restoration", "segmentation", "matting"}
GGUF_PROFILES = {
    "flux2-klein": {"image_to_image", "instruction_edit"},
    "img2img": {"image_to_image"},
    "inpaint": {"image_to_image", "mask_inpaint"},
}


def bad(message):
    return EngineError("MODEL_INVALID", message)


@dataclass(frozen=True)
class Model:
    id: str
    backend: str
    architecture: str
    profile: str
    files: dict
    capabilities: tuple
    defaults: dict
    options: dict
    manifest: Path | None
    display_name: str
    variant: str | None
    adapters: tuple

    def info(self):
        return dict(id=self.id, backend=self.backend, architecture=self.architecture,
                    profile=self.profile, capabilities=list(self.capabilities), defaults=self.defaults,
                    manifest=str(self.manifest) if self.manifest else None,
                    displayName=self.display_name, variant=self.variant)


def local_file(root, value, suffixes):
    if not isinstance(value, str) or not value or "\x00" in value or "://" in value:
        raise bad("A local file path is required")
    path = (root / value).resolve()
    if path.suffix.lower() not in suffixes or not path.is_file():
        raise bad(f"Missing or unsupported model component: {path}")
    return path


def parse(data, root, manifest=None):
    identifier, backend, architecture = (data.get(key) for key in ("id", "backend", "architecture"))
    profile = data.get("profile", architecture)
    if (data.get("schemaVersion", "1.0") != "1.0" or not isinstance(identifier, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", identifier)
            or identifier == "mock" or not isinstance(architecture, str) or not architecture):
        raise bad("Invalid model manifest identity or schemaVersion")
    files, defaults, options = (data.get(key, {}) for key in ("files", "defaults", "options"))
    display_name, variant = data.get("displayName", identifier), data.get("variant")
    adapters = data.get("adapters", [])
    if not isinstance(display_name, str) or not display_name.strip() or not isinstance(adapters, list):
        raise bad("Invalid model displayName or adapters")
    resolved_adapters = []
    if not all(isinstance(item, dict) for item in (files, defaults, options)):
        raise bad("files, defaults and options must be objects")
    if backend == "onnx" and data.get("format") == "onnx":
        if profile not in ("rgb", "matte"):
            raise bad("ONNX profile must be rgb or matte")
        if files.keys() != {"model"}:
            raise bad("ONNX requires files.model")
        resolved = {"model": local_file(root, files["model"], {".onnx"})}
        supported = {"restoration"} if profile == "rgb" else {"segmentation", "matting"}
        if (options.keys() - {"layout"} or options.get("layout", "NCHW") not in ("NCHW", "NHWC")
                or defaults):
            raise bad("ONNX accepts options.layout NCHW or NHWC and no inference defaults")
    elif backend == "stable-diffusion.cpp" and data.get("format") in ("gguf", "safetensors"):
        if not isinstance(profile, str) or profile not in GGUF_PROFILES:
            raise bad("Unknown stable-diffusion.cpp adapter profile")
        supported = GGUF_PROFILES[profile]
        components = {"diffusionModel", "textEncoder", "vae"} if profile == "flux2-klein" else {"model"}
        if files.keys() != components | {"executable"}:
            raise bad(f"Required component names: {', '.join(sorted(components | {'executable'}))}")
        resolved = {key: local_file(root, files[key], {".gguf", ".safetensors"}) for key in components}
        if "diffusionModel" in resolved or "model" in resolved:
            component = resolved.get("diffusionModel", resolved.get("model"))
            if component.suffix.lower() != "." + data["format"]:
                raise bad("Model checkpoint format does not match its file extension")
            with component.open("rb") as stream:
                header = stream.read(8)
                if component.suffix.lower() == ".gguf" and header[:4] != b"GGUF":
                    raise bad(f"Invalid GGUF header: {component.name}")
                if component.suffix.lower() == ".safetensors" and not 2 <= int.from_bytes(header, "little") < component.stat().st_size - 8:
                    raise bad(f"Invalid safetensors header: {component.name}")
        resolved["executable"] = local_file(root, files["executable"], {".exe", ""})
        if resolved["executable"].stem.lower() != "sd-cli":
            raise bad("files.executable must point to sd-cli")
        if (options.keys() - {"backend", "maxVramGiB"} or
                not isinstance(options.get("backend", "auto"), str)):
            raise bad("Unsupported stable-diffusion.cpp model options")
        if profile == "flux2-klein":
            from pipe_engine.inference.weight_files import diffusion_shapes, validate_klein, validate_lora

            variant = validate_klein(resolved, variant)
            diffusion = diffusion_shapes(resolved["diffusionModel"]) if adapters else None
            for adapter in adapters:
                if not isinstance(adapter, dict) or adapter.get("baseVariant") != variant:
                    raise bad("LoRA baseVariant must match the FLUX.2 Klein model")
                scale = adapter.get("scale", 1.0)
                if type(scale) not in (int, float) or not -10 <= scale <= 10 or not math.isfinite(scale):
                    raise bad("Invalid LoRA scale")
                path = local_file(root, adapter.get("path"), {".safetensors"})
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", path.stem):
                    raise bad("LoRA filename must use letters, digits, dots, hyphens or underscores")
                validate_lora(path, diffusion)
                resolved_adapters.append((path, scale))
    else:
        raise bad("Unsupported model backend or weight format")
    if adapters and profile != "flux2-klein":
        raise bad("LoRA requires a compatible FLUX.2 Klein adapter profile")
    if resolved_adapters and (len({path.parent for path, _ in resolved_adapters}) != 1
                              or len({path for path, _ in resolved_adapters}) != len(resolved_adapters)):
        raise bad("LoRA files must be distinct and in the same directory")
    caps = data.get("capabilities", sorted(supported))
    if (not isinstance(caps, list) or not caps or
            any(not isinstance(cap, str) or cap not in supported for cap in caps)):
        raise bad("Declared capabilities do not match the adapter profile")
    return Model(identifier, backend, architecture, profile, resolved,
                 tuple(sorted(set(caps))), defaults, options, manifest, display_name, variant, tuple(resolved_adapters))


def from_file(path):
    return parse(read_object(path), path.parent, path)


def builtin_files(root):
    directory = root / "models" / "flux2-klein-4b"
    if not directory.is_dir() and (root / "pipe_main.py").is_file():
        directory = root.parent / "models" / "flux2-klein-4b"
    bin_dir = root / "backends" / "stable-diffusion.cpp" / "master-1127-79dc7ca-vulkan"
    return dict(diffusionModel=directory / "flux-2-klein-4b-Q4_0.gguf",
                 textEncoder=directory / "Qwen3-4B-Q4_K_M.gguf",
                 vae=directory / "flux2-vae.safetensors", executable=bin_dir / "sd-cli.exe")


def builtin(root):
    files = builtin_files(root)
    if all(path.is_file() for path in files.values()):
        return parse(dict(id="flux2-klein-4b", backend="stable-diffusion.cpp", format="gguf",
                          architecture="flux2-klein", displayName="FLUX.2 Klein 4B",
                          files={key: str(path) for key, path in files.items()},
                          defaults={"width": 384, "height": 384, "steps": 4,
                                    "guidanceScale": 1.0, "sampler": "euler"}), root)
