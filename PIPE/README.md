# PIPE 使用指南

PIPE 是在本机执行传统图像编辑、AI 局部推理和硬件采样的 Windows 图像引擎。单次 CLI 以文件为输入输出。常驻 JSONL 服务提供会话、图像快照和任务控制。

- 开发环境在本目录运行时，以下示例中的 `pipe` 可替换为 `& .\.venv\Scripts\python.exe .\pipe_main.py`。也可在 PowerShell 定义一个临时函数后原样运行示例。
- 发行包从其所在目录以 `.\PIPE.exe` 代替 `pipe`。双击同目录的 `PIPE-GUI.exe`，或运行 `.\PIPE.exe gui` 启动参考界面。源码入口运行 `gui` 时会在项目默认的 `dist/PIPE` 目录查找界面程序。
- 示例中的 `D:/work` 表示调用者可读写的目录。先准备所引用的输入文件和父目录。含空格或中文的路径请加引号。

```powershell
function pipe { & .\.venv\Scripts\python.exe .\pipe_main.py @args }
pipe --version
pipe --help
pipe image --help
pipe image convert --help
```

[实现版技术设计](PIPE_技术设计.md) · [JSONL 和 GUI 集成](docs/README.md) · [Windows 构建](build/README.md) · [模块索引](pipe_engine/README.md)

## 全局参数

公共选项可放在根命令、命令组或子命令处。每项选项建议只写一次。`-h` 与 `--help` 可查看当前位置的帮助。`--version` 是根命令选项。

| 选项 | 值和用法 |
| --- | --- |
| `--config PATH` | 指定 UTF-8 JSON 配置。省略时尝试读取 `%LOCALAPPDATA%/PIPE/config.json`，文件缺失时使用内置值。 |
| `--workspace PATH` | 指定缓存根目录，用于模型注册表、会话恢复、任务临时文件和诊断日志。默认是 `PIPE.exe` 同级的 `cache/`，源码运行时是项目根目录的 `cache/`。请将发行包解压到可写目录，或显式指定可写的工作区。多个独立 CLI 命令要共享模型注册表时使用同一个根目录。 |
| `--output-format text/json/jsonl` | 单次命令默认 `text`。 `json` 输出一个结果或错误对象。 `jsonl` 对长任务逐行输出确认和事件；查询输出单行响应。 `serve` 固定为 UTF-8 JSONL。 |
| `--threads N` | 非负整数，默认 `0`。正数设置调用进程的 OpenCV 线程数，并传给 ONNX 工作进程用于算子内部线程数。ONNX 收到 0 时使用 2。独立图像工作进程与外部 `sd-cli` 沿用各自的线程设置。 |
| `--log-level debug/info/warning/error` | 默认 `info`。 `debug` 和 `info` 包含普通阶段日志，`warning` 和 `error` 会省略这些日志。任务阶段及终态事件仍正常发送。 |
| `--offline true/false` | 默认 `true`。设置 `engine info` 显示的离线策略。当前模型适配器都以本地权重运行，两个选项值下均无模型自动下载。 |
| `--memory-limit-mb N` | 工作进程树 RSS 采样预算，单位实际为 MiB。默认 `0` 表示关闭此预算。正数超限时中止任务，返回 `RESOURCE_EXHAUSTED`。 |

```powershell
pipe engine info --config "D:/work/pipe.json" --workspace "D:/work/cache" --threads 2 --log-level warning --offline true --memory-limit-mb 768 --output-format json
pipe engine health
pipe engine capabilities --output-format json
```

## 命令速查

| 命令组 | 可用子命令与示例 |
| --- | --- |
| `engine` | `info` 查看程序与协议版本，`health` 查看健康状态，`capabilities` 列出命令、格式、传统工具和后端。例 `pipe engine capabilities --output-format json`。 |
| `image` | `info` 读取文件属性，`convert` 转格式，`preview` 生成缩略图，`tile` 提取金字塔瓦片。见下节。 |
| `edit` | `list` 列出传统工具，`describe --operation sharpen` 查看参数，`run` 执行编辑。 |
| `ai` | `list` 列出已启用操作与对应模型，`describe --operation custom` 查看操作要求，`run` 发起推理。 |
| `backend` | `list` 列出后端，`info --id onnx` 查询，`validate --id onnx` 探测运行组件。查询与验证省略 ID 时默认为 `mock`。 |
| `model` | `list` 列已知模型，`info --id 模型ID` 查详情，`validate --id 模型ID` 检查清单和后端，`add --manifest 文件` 注册，`remove --id 模型ID` 注销自定义条目。注销保留模型与清单文件。 |
| `hardware` | `info` 单次采样，`monitor` 连续采样，按 Ctrl+C 结束。 |
| `cache` | `info` 查看目录和分类占用，`clean` 检查或执行清理。 |
| `serve` | 启动常驻 JSONL 服务。见本指南末尾。 |
| `gui` | 启动参考 GUI。此入口使用独立启动器，调用形式为 `PIPE.exe gui`。 |

## 图像参数与示例

| 选项 | 适用命令与取值 |
| --- | --- |
| `--input PATH` | 四个 `image` 子命令以及 `edit run`、真实 `ai run` 的输入文件。支持 JPEG、PNG、BMP、TIFF、BigTIFF 与 WebP。 |
| `--page N` | 上述文件命令的 TIFF 页序号，从 0 开始，默认 0。只输出所选页。 |
| `--output PATH` | `image convert`、`edit run`、真实 `ai run` 的输出文件。 |
| `--format FORMAT` | 以上三个写入命令，默认按输出扩展名推断。接受 `jpg`、`jpeg`、`png`、`bmp`、`tif`、`tiff`、`bigtiff`、`webp`。显式格式应与扩展名一致，以便其他程序识别。 |
| `--quality N` | 整数 1–100，默认 90。传给 JPEG、WebP 和 TIFF 的编码器；PNG 由压缩级别控制。WebP 当前使用无损编码。 |
| `--compression VALUE` | PNG 接受整数 0–9，默认 6。TIFF/BigTIFF 接受 `none`、`lzw`、`deflate`（默认）、`packbits`、`zstd`、`jpeg`。TIFF 的 JPEG 压缩要求 8 位且无 Alpha。其余输出格式省略本选项。 |
| `--overwrite` / `--no-overwrite` | 写入命令的布尔开关，默认禁止覆盖。覆盖源文件时检查磁盘上的原文件身份，且多页源文件只允许另存为单页文件。 |
| `--preserve-metadata` / `--no-preserve-metadata` | 写入命令的布尔开关，配置默认保留。按格式保留 DPI 和可保存的 ICC、EXIF、XMP、IPTC。目标格式无法携带的元数据通过 `warnings` 返回。 |
| `--max-width N`、`--max-height N` | 仅 `image preview`，各为 1–4096，默认各 1024。按比例缩小。 |
| `--level N` | 仅 `image tile`。默认 0 表示原始分辨率，层级每升一级时边长约减半。最大层级由图像尺寸决定。 |
| `--col N`、`--row N` | 仅 `image tile`。分别为从 0 起算的瓦片列和行，默认各 0。边缘瓦片尺寸可能小于配置的 `image.tileSize`。 |
| `--x N`、`--y N` | `--col`、`--row` 的别名，单位仍为瓦片索引。两种写法同时提供时使用 `--col` 和 `--row`。结果中的 `x` 和 `y` 则是该层的像素偏移。 |

```powershell
pipe image info --input "D:/work/扫描.tif" --page 0 --output-format json
pipe image convert --input "D:/work/扫描.tif" --page 0 --output "D:/work/扫描页.tif" --format tiff --compression deflate --preserve-metadata
pipe image convert --input "D:/work/照片.png" --output "D:/work/照片.jpg" --quality 92 --overwrite
pipe image convert --input "D:/work/照片.png" --output "D:/work/净化.png" --compression 6 --no-preserve-metadata --no-overwrite
pipe image preview --input "D:/work/扫描.tif" --max-width 800 --max-height 600 --output-format json
pipe image tile --input "D:/work/扫描.tif" --level 0 --col 0 --row 0 --output-format json
pipe image tile --input "D:/work/扫描.tif" --level 0 --x 0 --y 0
```

预览和瓦片返回 PNG 路径，单次 CLI 生成的显示文件保留给调用者。需要逐像素验证时输出 PNG 或无损 TIFF，并选择能表示原位深和 Alpha 的格式。JPEG、BMP、WebP 要求 8 位输入，JPEG 和 BMP 要求无 Alpha。PNG 支持 8 或 16 位无符号灰度／RGB 图像及其 Alpha。

## 传统编辑

`edit describe` 与 `edit run` 使用 `--operation` 选择算法。`edit run --request PATH` 从 UTF-8 JSON 文件读取区域、算法参数及 IO 字段。请求文件中同名任务字段优先于该子命令的直接参数。直接执行默认使用整图和算法默认值。

```powershell
pipe edit list
pipe edit describe --operation denoise --output-format json
pipe edit run --operation sharpen --input "D:/work/扫描.png" --output "D:/work/锐化.png"
pipe edit run --request "D:/work/edit.json" --output-format jsonl
```

Windows 客户端将四个匹配算子归在「色彩调整」下，基础 RGB 增益仍使用 `color_balance`。

| 匹配算子 | 参数与默认值 |
| --- | --- |
| `color_lab_match` | `lStrength`、`aStrength`、`bStrength` 各 1，`maxGain=2`。 |
| `color_statistics_match` | `meanStrength=1`、`stdStrength=0.8`、`channelMode=rgb`、`maxGain=2`。 |
| `color_robust_linear` | 仅 AI 上下文。`outlierSigma=2.5`、`maxIterations=50`、`maxGain=2`、`channelMode=rgb`。 |
| `color_histogram_match` | `bins=256`（64、128、256 或 512），`channelMode=l`、`matchStrength=1`。 |

公共 `strength` 为 0–1，默认 1；`featherPixels` 为 0–128 原图像素，默认 8。外围模式 `surroundings` 的 `referencePadding` 为 1–512 原图像素，默认 32。可用 `edit describe` 查看完整参数约束。匹配支持无符号 8/16 位灰度和 RGB（含 Alpha），保持通道与位深，无损回填只写选区内的有效颜色像素。缺少样本时可缩小选区、增大参考距离或改用基础色彩调整。

例如将以下内容保存为 `D:/work/edit.json`，用上面的 JSONL 命令运行。

```json
{
  "input": "D:/work/edited.tif",
  "output": "D:/work/corrected.tif",
  "operation": "color_lab_match",
  "region": {"type": "rectangle", "x": 24, "y": 16, "width": 96, "height": 64},
  "parameters": {"referenceMode": "surroundings", "referencePadding": 32, "strength": 0.8, "featherPixels": 8},
  "timeoutMs": 30000
}
```

JSONL 常驻服务可使用 `referenceMode=ai_context`。从同一会话的 AI 结果取 `colorReferenceId`，作为传统请求的 `parameters.referenceId`，同时指定对应的 `sessionId`、`baseVersion` 和选区。AI 模式省略 `referencePadding`。文件 CLI 支持外围参考。内置匹配只在用户发起传统编辑时执行。

`edit.json` 可直接照下例填写，矩形必须落在图像范围内。

```json
{
  "input": "D:/work/扫描.png",
  "output": "D:/work/修整.png",
  "operation": "sharpen",
  "region": {"type": "rectangle", "x": 24, "y": 16, "width": 96, "height": 64},
  "parameters": {"amount": 1.5, "radius": 2, "threshold": 3},
  "timeoutMs": 30000
}
```

| 操作 | `parameters` 支持的字段 |
| --- | --- |
| `sharpen` | `amount` 0–10，默认 1；`radius` 0.1–100 像素，默认 1.5；`threshold` 0–255（8 位标尺），默认 0。 |
| `contrast` | `factor` 0–10，默认 1；`method` 为 `linear`（默认）或 `clahe`。 |
| `color_balance` | `red`、`green`、`blue` 各为 0–10 的增益，默认各 1。要求 RGB 或 RGBA。 |
| `denoise` | `method` 为 `bilateral`（默认）、`median`、`gaussian` 或 `nlm`；`strength` 0–100，默认 10，0 保留原样。 `nlm` 仅支持 8 位。 |
| `crop` | 参数对象可省略或用 `{}`。由全图或矩形 `region` 决定新画布。 |
| `mosaic` | `blockSize` 整数 1–2048 原图像素，默认 16，按画布左上角对齐。 |

矩形使用半开区间。多边形示例为 `{"type":"polygon","points":[[4,5],[90,12],[22,75]]}`。全图可写为 `{"type":"full"}` 或省略 `region`。位置以完成 EXIF 方向归一化的原图为准。完整格式见[图像模块](pipe_engine/imaging/README.md)。

长任务的 JSON 可加入正整数 `timeoutMs` 和 `memoryLimitMB`。超时从任务开始运行计时，省略或传 `null` 表示不设期限。任务内存上限与全局预算同时启用时取较小值。

## AI 推理和模型管理

V0.3 支持直接对 8 位和 16 位灰度图进行 AI 编辑，包括单通道扫描 JPEG。引擎以三通道 RGB 推理，彩色结果提交为 RGB/RGBA，选区外保留原灰度值。抠图保留灰度，只写入透明通道。支持文本指令的后端自动使用 PIPE 的保真约束。历史由 GUI 管理。

模型命令的 `--id` 是模型 ID，后端命令的 `--id` 是后端 ID。 `model add --manifest PATH` 从本地 JSON 清单注册模型，清单里的相对路径以清单目录为基准。真实推理在 `ai run` 使用 `--model-id ID` 或 `--manifest PATH` 二选一。省略时优先使用配置指定的模型，否则使用发行包自带的 `flux2-klein-4b`。权重和 Vulkan 推理组件分别位于 `PIPE.exe` 同级的 `models/` 和 `backends/`。 `--prompt TEXT` 用于 GGUF 推理且需有内容，ONNX 使用图像张量输入。 `ai describe` 与 `ai run` 可用 `--operation`，默认 `simulate`。

```powershell
pipe backend list
pipe backend info --id onnx
pipe backend validate --id stable-diffusion.cpp
pipe model add --workspace "D:/work/cache" --manifest "D:/work/models/restore.json"
pipe model list --workspace "D:/work/cache"
pipe model info --workspace "D:/work/cache" --id local-restore
pipe model validate --workspace "D:/work/cache" --id local-restore
pipe model remove --workspace "D:/work/cache" --id local-restore
pipe ai list
pipe ai describe --operation custom --output-format json
pipe ai run --operation simulate --output-format jsonl
pipe ai run --operation restore --manifest "D:/work/models/restore.json" --input "D:/work/扫描.png" --output "D:/work/恢复.png"
pipe ai run --operation custom --model-id flux2-klein-4b --input "D:/work/物体.png" --output "D:/work/蓝色物体.png" --prompt "Make the main object blue"
pipe ai run --request "D:/work/ai.json" --output-format jsonl
```

```json
{
  "input": "D:/work/物体.png",
  "output": "D:/work/局部编辑.png",
  "operation": "custom",
  "modelId": "flux2-klein-4b",
  "prompt": "Make the main object blue",
  "region": {"type": "rectangle", "x": 60, "y": 60, "width": 160, "height": 160},
  "inference": {"width": 256, "height": 256, "steps": 4, "seed": 42},
  "composition": {"contextPadding": 64, "alignment": "auto", "featherRadius": 8}
}
```

| JSON 字段 | 用法 |
| --- | --- |
| `operation` | `simulate`、`restore`、`custom`、`remove_object`、`remove_watermark`、`replace_object`、`replace_background`、`remove_background`。可执行操作由模型能力决定，使用 `ai list` 查询。 |
| `inference` | GGUF 支持尺寸、步数、种子、采样器、引导、设备等选项。ONNX 支持 `width`、`height` 与 `device: "cpu"`。范围与清单示例见[后端模块](pipe_engine/inference/backends/README.md)。 |
| `composition.preserveOutside` | 必须为 `true`，默认 true。 |
| `composition.contextPadding` | 默认 16。单位由 `composition.contextPaddingUnit` 指定，`px` 接受非负整数，`percent` 接受非负有限数，按选区外接框宽高分别计算每侧外扩并向上取整。全图跳过外扩。 |
| `composition.featherRadius` | 选区内的羽化半径，整数 0–128，stable-diffusion.cpp 默认为 4，ONNX 默认为 0。 |
| `composition.enableFeather` | 默认开启。关闭时在原选区掩膜内直接回填。CLI 可用 `--no-enable-feather`。 |
| `preserveOriginalStyle` | 默认开启。控制是否追加 PIPE 保真提示词。CLI 可用 `--no-preserve-original-style`。 |
| `composition.alignment` | 默认 `auto`，局部编辑按锚点一致性决定是否调用 ECC。上下文不足或置信度低时返回失败。`none` 使用原坐标映射并保留通用回填检查。 |
| `composition.colorMatch` | 布尔值。默认 false，启用时可依据上下文做颜色偏移校正。 |

可用 `{"operation":"simulate","inference":{"steps":4,"delayMs":20,"fail":false}}` 验证初次连接。测试强制结束时可单独指定 `{"inference":{"unresponsive":true}}`，它会启动模拟工作进程和子进程。

### AI 照片编辑示例

在项目根目录打开 PowerShell，在支持 Vulkan 的 Windows 电脑上运行以下命令。PIPE 0.3 发行包自带 FLUX.2 Klein 4B，后端会自动选择设备并按原像素范围补边。下方示例图来自 0.2.0，实际生成结果随版本与推理设置而异。

```powershell
$pipe = (Resolve-Path '.\dist\0.3\PIPE\PIPE.exe').Path
$samples = (Resolve-Path '.\docs\examples').Path
$output = Join-Path (Split-Path $pipe) 'cache\readme-examples'
New-Item -ItemType Directory -Path $output -Force | Out-Null
& $pipe model validate --id flux2-klein-4b
```

若使用构建脚本的默认输出位置，将第一行路径改为 `.\dist\PIPE\PIPE.exe`。

#### 移除照片里的车辆和行人

```powershell
$request = Join-Path $output 'street.json'
@{
    operation = 'remove_object'
    input = Join-Path $samples 'street-before.jpg'
    output = Join-Path $output 'street-after.webp'
    overwrite = $true
    prompt = 'Remove all vehicles, including the yellow bus, white van and parked cars, and remove all pedestrians. Reconstruct the empty asphalt road, tram tracks and sidewalks naturally. Preserve the buildings, perspective, sky and lighting.'
    inference = @{ steps = 4; seed = 42 }
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $request -Encoding UTF8
& $pipe ai run --request $request --output-format json
```

| 编辑前 | 编辑后 |
| --- | --- |
| ![有车辆和行人的街景](docs/examples/street-before.jpg) | ![移除车辆和行人后的街景](docs/examples/street-after.webp) |

#### 将头发改成铜红色、上衣改成深青色

```powershell
$request = Join-Path $output 'portrait.json'
@{
    operation = 'custom'
    input = Join-Path $samples 'portrait-before.jpg'
    output = Join-Path $output 'portrait-after.webp'
    overwrite = $true
    prompt = "Change the woman's hair to vivid copper red and her cream blouse to deep teal. Keep her face, pose, hairstyle, jewelry, background and lighting the same."
    inference = @{ steps = 4; seed = 42 }
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $request -Encoding UTF8
& $pipe ai run --request $request --output-format json
```

| 编辑前 | 编辑后 |
| --- | --- |
| ![棕发和浅色上衣的人像](docs/examples/portrait-before.jpg) | ![铜红色头发和深青色上衣的人像](docs/examples/portrait-after.webp) |

## 监控、缓存与常驻模式

```powershell
pipe hardware info --output-format json
pipe hardware monitor --telemetry-interval 500 --output-format jsonl
pipe cache info --output-format json
pipe cache clean --scope unused --dry-run true
pipe cache clean --scope unused --dry-run false
pipe cache clean --scope recovery --dry-run false --confirm-discard true
pipe serve --transport stdio --telemetry task --telemetry-interval 1000
```

| 选项 | 用法 |
| --- | --- |
| `--telemetry-interval MS` | `hardware monitor` 和 `serve` 的采样间隔。整数 500–10000 毫秒，默认使用配置或 1000。连续监控输出选 `text` 或 `jsonl`。 |
| `--scope unused/session/recovery` | `cache clean` 的清理范围，默认 `unused`，针对退出实例的孤立数据。 `session` 用在常驻接口中清理活跃会话的无引用块；CLI 无活跃会话时报告跳过。 `recovery` 针对未保存编辑的恢复数据。 |
| `--dry-run true/false` | 默认 true，只预览本次显式清理。需要执行时显式传 false。每次启动新 CLI 或服务时，启动扫描仍可能先回收退出实例的缓存。 |
| `--confirm-discard true/false` | 默认 false。永久删除恢复数据时传 true 并关闭试运行。 |
| `--transport stdio` | `serve` 唯一支持的传输方式，默认 stdio。 |
| `--telemetry off/task/always` | `serve` 周期采样模式。覆盖配置，默认 off。 `task` 随长任务运行，`always` 在整个服务期运行。 |
| `--owner-pid PID` | GUI 托管启动时由 GUI 传入自己的 PID。 |
| `--owner-created SECONDS` | GUI 所有者进程的 UTC Unix 创建时间，可含小数。 |
| `--owner-job NAME` | GUI 为引擎建立的 Windows Job Object 名称。三个所有者参数同时提供，且引擎必须已加入此 Job。 |
| `--heartbeat` | 开启心跳监督，GUI 应发送 `engine.heartbeat`，默认超时 15000 毫秒。 |

```powershell
# 以下值由 GUI 端取得，并在加入 Job 后恢复引擎线程
pipe serve --owner-pid $ownerPid --owner-created $ownerCreated --owner-job $ownerJob --heartbeat
```

常驻模式启动后，通过 stdin 逐行发送 JSON 对象。 `image.open`、`image.close`、`image.save`、`image.save_as`、`image.retain`、`session.*`、`model.load`、`model.unload`、`task.*`、`engine.processes`、`engine.heartbeat`、`engine.shutdown` 与 `telemetry.configure` 使用服务协议。逐行消息与完整生命周期见[协议模块](pipe_engine/protocol/README.md)。

```jsonl
{"protocolVersion":"1.1","requestId":"r1","command":"image.open","parameters":{"input":"D:/work/扫描.png"}}
{"protocolVersion":"1.1","requestId":"r2","command":"telemetry.configure","parameters":{"mode":"task","intervalMs":500,"metrics":["cpu","memory","gpu","process"]}}
{"protocolVersion":"1.1","requestId":"r3","command":"cache.clean","sessionId":"替换为实际会话ID","parameters":{"scope":"session","dryRun":true}}
```

## 配置、返回值和验收

配置字段、默认值和单位见[实现版技术设计](PIPE_技术设计.md#配置与预算)。单次命令输出的 JSON 包含 `ok`、`result` 或 `error`。错误的 `code` 供程序分支处理，`message` 适合显示。CLI 退出码 `0` 表示成功，`1` 表示其他错误，`2` 为参数或过期版本，`3` 为文件或 IO，`4` 为模型或后端，`5` 为资源不足，`6` 为取消或超时。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/integration
.\.venv\Scripts\python.exe -B tests/benchmark/scan_io.py --sample tests/fixtures/image/T01_0008.jpg
.\build\build-windows.ps1
```

启用真实 GGUF 测试前可设置 `$env:PIPE_TEST_GGUF = '1'`。小图推理、恢复和压力基准范围见[测试目录](tests/README.md)与[基准记录](tests/benchmark/README.md)。
