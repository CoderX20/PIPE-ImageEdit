"""Run a local stable-diffusion.cpp binary with explicit, validated arguments."""

import math
import re
import secrets
import subprocess
from time import monotonic

from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.core.processes import ProcessTree


FIDELITY_INSTRUCTION = (
    "Perform only the requested edit. Preserve the original composition, geometry, lighting, colors, "
    "brightness, fine texture, and background structure outside the intended edit area. Preserve boundary "
    "details for accurate alignment and seamless compositing. Avoid unrelated retouching, restyling, "
    "reframing, and redrawing. Keep the output spatially consistent with the input image."
)


def cli_help(executable):
    try:
        probe = subprocess.run([str(executable), "--help"], capture_output=True,
                               timeout=10, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as error:
        raise EngineError("BACKEND_FAILED", f"Could not probe sd-cli: {error}") from error
    if probe.returncode:
        raise EngineError("BACKEND_FAILED", "sd-cli help failed")
    return probe.stdout + probe.stderr


def validate_cli(model):
    help_text = cli_help(model.files["executable"])
    flags = {"--backend", "--diffusion-model", "--llm", "--vae", "--ref-image"} if model.profile == "flux2-klein" else {"--model", "--init-img"}
    if model.profile == "inpaint":
        flags.add("--mask")
    if model.adapters:
        flags.add("--lora-model-dir")
    missing = sorted(flag for flag in flags if flag not in help_text)
    if missing:
        raise EngineError("CAPABILITY_MISSING", "sd-cli lacks required options: " + ", ".join(missing))


def options(model, request, width, height):
    allowed = {"width", "height", "steps", "seed", "guidanceScale", "sampler",
               "negativePrompt", "strength", "device", "allowCpuOffload"}
    values = dict(model.defaults, **request)
    if values.keys() - allowed:
        raise invalid("Unsupported sd-cli inference options")
    for key, native in (("width", width), ("height", height)):
        padded = max(64, (native + 15) // 16 * 16)
        if padded > 2048:
            raise EngineError("RESOURCE_EXHAUSTED",
                              "Selection plus context exceeds the GGUF input limit. Reduce the selection or context.")
        values[key] = request.get(key, padded)
        if type(values[key]) is not int or values[key] < padded:
            raise invalid("Model dimensions cannot be smaller than the source region plus context")
    for key, default in (("steps", 4), ("seed", -1)):
        values.setdefault(key, default)
        if type(values[key]) is not int:
            raise invalid(f"{key} must be an integer")
    if any(not 64 <= values[key] <= 2048 or values[key] % 16 for key in ("width", "height")):
        raise invalid("GGUF width and height must be multiples of 16 within 64–2048")
    if not 1 <= values["steps"] <= 100 or not -1 <= values["seed"] < 2**63:
        raise invalid("Invalid inference steps or seed")
    if values["seed"] == -1:
        values["seed"] = secrets.randbits(31)
    for key, limit in (("guidanceScale", 30), ("strength", 1)):
        if key in values and (type(values[key]) not in (int, float) or not 0 <= values[key] <= limit
                              or not math.isfinite(values[key])):
            raise invalid(f"Invalid {key}")
    if model.profile == "flux2-klein" and "strength" in values:
        raise invalid("FLUX reference editing does not support strength")
    if model.profile == "flux2-klein" and values.get("negativePrompt"):
        raise invalid("This FLUX profile does not support negativePrompt")
    if not isinstance(values.get("negativePrompt", ""), str):
        raise invalid("negativePrompt must be a string")
    if values.get("sampler", "euler") not in ("euler", "euler_a", "heun", "dpm2", "dpm++2m"):
        raise invalid("Unsupported sampler")
    if type(values.get("allowCpuOffload", True)) is not bool:
        raise invalid("allowCpuOffload must be a boolean")
    return values


def infer(model, image, output, mask, prompt, opts, task, *, preserve_style=True):
    files = model.files
    args = [str(files["executable"])]
    if model.profile == "flux2-klein":
        args += ["--diffusion-model", str(files["diffusionModel"]), "--llm", str(files["textEncoder"]),
                 "--vae", str(files["vae"]), "-r", str(image)]
    else:
        args += ["-m", str(files["model"]), "-i", str(image)]
        if mask:
            args += ["--mask", str(mask)]
    device = opts.get("device", model.options.get("backend", "auto"))
    if isinstance(device, str) and re.fullmatch(r"(?:cuda|vulkan):\d+", device, re.I):
        device = device.replace(":", "")
    if not isinstance(device, str) or not re.fullmatch(
            r"(?:[A-Za-z0-9]+|(?:diffusion|te|vae)=[A-Za-z0-9]+)(?:,(?:diffusion|te|vae)=[A-Za-z0-9]+)*",
            device):
        raise invalid("Invalid sd-cli device assignment")
    if device.lower() != "auto":
        args += ["--backend", device]
    prompt = prompt.strip()
    if preserve_style:
        prompt = f"{prompt}\n\n{FIDELITY_INSTRUCTION}"
    if model.adapters:
        validate_cli(model)
        args += ["--lora-model-dir", str(model.adapters[0][0].parent)]
        prompt += "".join(f"<lora:{path.stem}:{scale}>" for path, scale in model.adapters)
    args += ["--mmap", "--vae-tiling", "-p", prompt, "-o", str(output),
             "-W", str(opts["width"]), "-H", str(opts["height"]),
             "--steps", str(opts["steps"]), "-s", str(opts["seed"]),
             "--sampling-method", opts.get("sampler", "euler")]
    if "allowCpuOffload" in opts:
        args += ["--auto-fit", "on" if opts["allowCpuOffload"] else "off"]
    budget = model.options.get("maxVramGiB", {})
    if not isinstance(budget, dict) or any(not re.fullmatch(r"[A-Za-z0-9]+", key)
                                          or type(value) not in (int, float) or not 0 < value <= 256
                                          for key, value in budget.items()):
        raise invalid("Invalid model options.maxVramGiB")
    if budget and "device" not in opts:
        args += ["--max-vram", ",".join(f"{key}={value}" for key, value in budget.items())]
    for key, flag in (("guidanceScale", "--cfg-scale"), ("negativePrompt", "-n"),
                      ("strength", "--strength")):
        if key in opts:
            args += [flag, str(opts[key])]
    log = output.with_suffix(".log")
    started = monotonic()
    try:
        with log.open("wb") as stream:
            tree = ProcessTree(args, cwd=output.parent, stdin=subprocess.DEVNULL,
                               stdout=stream, stderr=subprocess.STDOUT)
            task.attach(tree, "gguf-worker")
            try:
                while tree.child.poll() is None:
                    task.cancelled.wait(0.15)
                    task.guard()
                task.check()
                code = tree.child.returncode
            finally:
                tree.finish()
                task.detach(tree)
    except OSError as error:
        raise EngineError("BACKEND_FAILED", f"Could not run sd-cli: {error}") from error
    if code or not output.is_file():
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 3800))
            diagnostic = stream.read().decode("utf-8", "replace")
        if re.search(r"out of (?:device )?memory|(?:vk|cuda)_error_out_of_(?:device_)?memory", diagnostic, re.I):
            raise EngineError("RESOURCE_EXHAUSTED", "Insufficient memory for the selected model",
                              {"diagnostic": diagnostic})
        raise EngineError("BACKEND_FAILED", f"sd-cli exited with code {code}",
                          {"diagnostic": diagnostic})
    return {"seed": opts["seed"], "backendElapsedMs": round((monotonic() - started) * 1000)}
