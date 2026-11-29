# AI 后端适配器

适配器把统一局部推理流程映射到本机运行组件。ONNX 使用独立 Python 工作进程，GGUF 使用本地 SD CLI，模拟后端用于测试任务事件。当前两种真实后端均通过文件交换中间图像。

## ONNX Runtime

`available()` 查找运行库，`validate()` 探测 CPU provider。 `Worker.load(model, threads, task)` 加载模型并返回固定或动态尺寸信息；`Worker.call(command, task, **params)` 发送内部请求；`close()` 释放进程。布局为 `NCHW` 或 `NHWC`，批量为 1，输入是 float32 RGB，输出为同尺寸 float32，值域 0–1。 `rgb` 配置输出三通道并提供 `restoration`，`matte` 输出一通道并提供 `segmentation/matting`。

```json
{
  "schemaVersion": "1.0",
  "id": "local-restore",
  "backend": "onnx",
  "format": "onnx",
  "architecture": "my-restore",
  "profile": "rgb",
  "files": {"model": "restore.onnx"},
  "capabilities": ["restoration"],
  "options": {"layout": "NCHW"}
}
```

`inference.width/height` 允许 1–4096 的整数，固定维度必须匹配模型签名，缺省使用模型固定值或上下文尺寸。 `device` 当前只接受 `cpu`。ONNX 推理使用空提示词，清单 `defaults` 保持空对象。

## stable-diffusion.cpp

`validate_cli(model)` 检查 SD CLI 选项。 `options(model, request, width, height)` 合并并校验任务参数。 `infer(model, image, output, mask, prompt, opts, task)` 在独立任务进程树运行，结束后检查输出文件并报告实际总耗时。

| 适配配置 | 组件和能力 |
| --- | --- |
| `flux2-klein` | `files.executable`、`diffusionModel`、`textEncoder`、`vae`。向 SD CLI 提供参考图。能力为 `image_to_image/instruction_edit`。 |
| `img2img` | `files.executable`、`model`。使用初始图，提供 `image_to_image`。 |
| `inpaint` | `files.executable`、`model`。另传由选区生成的 mask，提供 `image_to_image/mask_inpaint`。 |

GGUF 清单使用 `backend: "stable-diffusion.cpp"`、`format: "gguf"`。组件可用相对于清单的路径；可执行文件命名为 `sd-cli` 或 `sd-cli.exe`。 `options.backend` 可以配置设备分配，`options.maxVramGiB` 是设备名到 0–256 GiB（大于 0）的映射。任务显式指定 `inference.device` 时，后端使用新的设备分配，且不传清单中的显存预算映射。

| `inference` 字段 | 取值 |
| --- | --- |
| `width`、`height` | 64–2048，16 的倍数；缺省按上下文尺寸向上取整并限制到 64–1024。本地 FLUX 预设覆写为 384。 |
| `steps`、`seed` | 步数 1–100，默认 4。种子整数从 -1 到 2⁶³−1，-1 为随机并回报实际生成的种子。 |
| `guidanceScale`、`strength` | 前者 0–30，后者 0–1。FLUX 参考编辑使用引导值，`strength` 用于其他图生图配置。 |
| `sampler` | `euler`（默认）、`euler_a`、`heun`、`dpm2`、`dpm++2m`。 |
| `negativePrompt` | 字符串，非空值用于非 FLUX 配置。 |
| `device`、`allowCpuOffload` | 可用 `cpu`、设备名或如 `diffusion=Vulkan1,te=cpu,vae=Vulkan1` 的分配表达式。显式布尔值通过 `--auto-fit on/off` 传递。 |

真实推理要求非空提示词。 `backendElapsedMs` 包括进程期间的模型加载与推理，独立加载耗时等未取得时为 `null`。

## 模拟后端

`mock.infer(params, task)` 支持 `operation=simulate`，模型 ID 缺省为 `mock`。 `inference.steps=4`（1–100），`delayMs=20`（0–1000），`fail=false`。单独提供 `inference.unresponsive=true` 时走核心的模拟进程树，用来验证强制终止。
