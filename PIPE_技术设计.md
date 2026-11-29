# PIPE — Python Image Process Engine

> 技术设计规范 v1.1 · 2026-11-25 · 草案

## 1. 定位与边界

PIPE 是独立的本地图像计算引擎，以 Python 实现业务和算法调度，以 PIPE.exe 提供 CLI 及常驻 STDIO 接口。不依赖 GUI，不要求网络服务，不绑定特定模型或推理框架。目标为 Windows x64，后续可移植。支持约 200 MB 的扫描文件、传统处理、生成式编辑及专项模型、15 步历史、实时事件和可选硬件遥测。所有指标为拟定要求，尚未实测。

核心原则：计算与界面解耦；控制消息与像素数据分离；算法与模型后端分离；本地优先；磁盘优先；选区外像素严格保护；事务式提交。

## 2. 总体架构

```mermaid
flowchart TD
    GUI[任意 GUI / 脚本 / 第三方应用] <-->|CLI / JSONL STDIO| CORE[PIPE.exe: 协议与任务调度]
    CORE --> IMG[图像 IO / 分块存储 / ROI / Mask]
    CORE --> ALG[传统算法注册中心]
    CORE --> HIST[会话 / 版本 / 历史事务]
    CORE <--> AI[独立 AI Worker / 后端适配器]
    CORE <--> TEL[事件与硬件遥测]
    IMG <--> DISK[(本地工作目录)]
    HIST <--> DISK
    AI <--> DISK
    AI --> BACK[SD.cpp / ONNX / Diffusers / ComfyUI]
    TEL --> HW[CPU / RAM / GPU / VRAM / 磁盘]
```

| 模块 | 职责 |
|---|---|
| Core | 命令解析、会话、任务、取消、资源预算、异常 |
| Protocol | 请求/响应、事件、版本协商、STDIO |
| Imaging | IO、元数据、工作存储、金字塔、瓦片、Mask、合成 |
| Algorithms | 传统算法注册、参数校验、分块执行 |
| Inference | 模型注册、能力发现、后端适配、独立子进程 |
| History | 写时复制、版本索引、撤销重做、事务与恢复 |
| Telemetry | 任务日志、模型指标、硬件采样 |

## 3. 功能与命令规范

两种运行方式：单次 CLI 命令执行完毕退出；常驻模式由 GUI 启动 `PIPE.exe serve --transport stdio`，跨任务复用会话和模型。会话类命令只在常驻模式使用；单次 CLI 以 input/output 文件为输入输出，不保留内存会话。

### 3.1 命令目录

下表为常驻协议的 command 名称；CLI 使用空格分隔的对应命令组，复合名称用连字符，例如 `image save-as`。带 † 的接口只在常驻模式提供。

| 命令 | 用途 |
|---|---|
| engine.info / engine.capabilities / engine.health | 版本、能力、健康检查 |
| image.info / image.convert | 属性、格式转换 |
| image.open† / image.close† | 打开、关闭会话 |
| image.save† / image.save_as† | 保存、另存为 |
| image.preview / image.tile | 预览与瓦片 |
| image.histogram | 直方图（扩展） |
| edit.list / edit.describe / edit.run | 算法枚举、参数描述、执行 |
| ai.list / ai.describe / ai.run | AI 工具枚举、能力、执行 |
| model.list / model.info / model.add / model.remove / model.validate | 模型注册及检查 |
| model.load† / model.unload† | 按需加载和释放 |
| backend.list / backend.info / backend.validate | 后端检测 |
| history.list† / history.undo† / history.redo† / history.clear† | 编辑历史 |
| session.list† / session.recover† | 会话查询及恢复 |
| task.status† / task.cancel† / task.terminate† | 任务状态、协作取消、强制终止任务工作进程 |
| cache.info / cache.clean | 缓存路径、分类占用及安全清理 |
| engine.processes† | 查询本实例所属工作进程与任务映射 |
| hardware.info / hardware.monitor | 硬件查询、持续采样（CLI 持续至中断） |
| telemetry.configure† | 动态调整采样 |
| config.get / config.set | 配置管理 |
| engine.shutdown† | 安全退出 |
| serve | 常驻进程入口（CLI） |

### 3.2 全局参数

| 参数 | 默认 | 含义 |
|---|---|---|
| --help / --version | — | 帮助/版本 |
| --config PATH | 用户配置 | 配置文件 |
| --workspace PATH | 自动分配 | 工作目录 |
| --output-format text/json/jsonl | text | 单次命令输出方式；serve 固定 JSONL |
| --log-level LEVEL | info | 日志等级 |
| --threads N | auto | CPU 线程预算 |
| --memory-limit-mb N | auto | 引擎主动管理的内存预算，非 OS 硬限制 |
| --telemetry off/task/always | off | 周期硬件采样模式 |
| --telemetry-interval MS | 1000 | 500–10000 ms |
| --owner-pid PID | 无 | serve 托管模式的 GUI 所有者 PID，须同时验证进程身份 |
| --offline true/false | true | 默认禁止后端自动联网下载；首版仅本地后端 |

参数优先级：任务参数 > CLI > 用户配置 > 内置默认值。离线策略不得被单任务绕过。

```powershell
PIPE.exe image info --input "D:/scan.tif" --output-format json
PIPE.exe image convert --input "D:/scan.tif" --output "D:/scan.png"
PIPE.exe edit run --request "D:/tasks/sharpen.json"
PIPE.exe ai run --request "D:/tasks/repair.json"
PIPE.exe model add --manifest "D:/models/edit.json"
PIPE.exe model validate --id local-edit
PIPE.exe serve --transport stdio --telemetry task
```

### 3.3 图像 IO

支持 JPEG/JPG、PNG、BMP、TIFF、WebP；BigTIFF 纳入大图测试；多页 TIFF 首版支持指定页读取并以单页输出，禁止无提示覆盖多页源文件。GIF 静态帧可作为扩展。保留适用的 DPI、ICC、位深、Alpha 与元数据；格式不支持时返回警告，禁止静默降位深。EXIF 方向归一化后建立编辑坐标，保存时更新方向标记。保存使用同目录临时文件，验证后原子替换；失败保留原文件。

IO 参数：`input`、`output`、`format`、`quality`（1–100）、`compression`、`page`（从0开始）、`preserveMetadata`（true）、`overwrite`（false，明确授权覆盖时为 true）。图像信息返回 width、height、channels、bitDepth、colorSpace、dpiX/Y、fileSizeBytes、estimatedDecodedBytes、pageCount。

### 3.4 编辑区域

坐标以当前已提交版本的原始分辨率像素为准，左上原点，x 向右、y 向下；矩形使用半开区间。请求必须携带 `baseVersion`（会话模式）以拒绝过期选区。多边形至少三个非共线点，首版拒绝自交及越界。Mask 文件为可选扩展，尺寸必须匹配当前图像。

```json
{"type":"full"}
{"type":"rectangle","x":100,"y":200,"width":1024,"height":768}
{"type":"polygon","points":[[100,200],[500,180],[680,450],[200,600]]}
{"type":"mask","path":"D:/workspace/mask.png"}
```

未提供 region 默认 full，不提前分配全图 Mask。矩形/多边形只在任务提交时生成必要局部掩膜。裁剪首版仅接受矩形或全图；旋转、缩放等改变画布几何的操作仅允许全图。局部算法默认严格保留授权选区外像素。

### 3.5 传统算法与参数

| operation | 参数及建议默认值 | 计算类型 |
|---|---|---|
| sharpen | amount=1.0, radius=1.5 px, threshold=0 | 邻域 |
| contrast | factor=1.0, method=linear / clahe | 局部/全局统计 |
| brightness | offset=0（归一化范围 -1 至 1） | 逐像素 |
| color_balance | red=1, green=1, blue=1 | 逐像素 |
| saturation | factor=1 | 逐像素 |
| gamma | gamma=1（大于0） | 逐像素 |
| denoise | method=bilateral / median / gaussian / nlm, strength=10（按方法定义） | 邻域 |
| blur | sigma=1.5 px | 邻域 |
| crop | region=rectangle | 几何 |
| mosaic | blockSize=16 px（全图坐标锚定） | 分块 |
| grayscale | 无；局部处理保持通道数 | 逐像素 |
| threshold | method=otsu / fixed, value=128（8位尺度） | 全局/逐像素 |
| rotate | angle=90, expand=true | 几何 |
| flip | axis=horizontal / vertical | 几何 |
| resize | width,height,interpolation | 几何 |
| inpaint | method=telea / ns, radius=3 px, mask | 邻域/ROI |

首版必做 sharpen、contrast、color_balance、denoise、crop、mosaic；其余为建议扩展。算法通过 describe 返回 JSON Schema（类型、范围、默认值、支持位深/区域、计算类型）；不支持参数应返回明确错误。数值单位与具体方法须由实现测试后冻结。

`sharpen.json`：

```json
{"input":"D:/input.tif","output":"D:/out.tif","operation":"sharpen","region":{"type":"full"},"parameters":{"amount":1.5,"radius":2.0}}
```

## 4. 多推理后端与模型管理

| 后端 | 格式 | 能力方向 | 优先级 |
|---|---|---|---|
| stable-diffusion.cpp | GGUF 等受支持格式 | 生成式编辑、原生修复（按模型） | P0 |
| ONNX Runtime | ONNX | 抠图、分割、修复、超分 | P0 |
| Diffusers/PyTorch | Safetensors/本地模型目录 | 扩散及实验模型 | P1 |
| ComfyUI | 本地工作流与模型 | 复杂工作流 | P1 |
| llama.cpp | GGUF | 可选语义理解、指令解析（非默认生图） | P2 |
| OpenVINO / TensorRT | 受支持模型或设备专用产物 | 专项加速 | P2 |

模型格式不等于模型能力；GGUF 不能保证可生图或可编辑。默认提供模型配置预设，不默认捆绑权重。实际可用架构、组件、授权、显存需求及后端版本须通过原型验证并锁定。MiniMax-H3-Image 可作为候选，不作为固定依赖。

模型 manifest 示例（组件仅为示意）：

```json
{
  "schemaVersion":"1.0", "id":"local-edit", "name":"Local Image Editor",
  "backend":"stable-diffusion.cpp", "architecture":"qwen-image-edit", "format":"gguf",
  "files":{"diffusionModel":"D:/models/model.gguf","textEncoder":"D:/models/encoder.gguf","vae":"D:/models/vae.safetensors"},
  "capabilities":["image_to_image","instruction_edit"],
  "defaults":{"steps":8,"seed":-1},
  "device":{"type":"cuda","index":0,"allowCpuOffload":true}
}
```

能力枚举：text_to_image、image_to_image、instruction_edit、mask_inpaint、segmentation、matting、restoration、super_resolution、vision_understanding、multi_image_reference。能力由适配器验证，不仅信任 manifest。工具启用按能力判断，而非仅检查 GGUF 扩展名。兼容性检查分静态文件/架构校验与实际加载测试，状态为 unconfigured、validating、invalid、ready、loading、loaded、running、error。模型注销不删除用户文件。默认懒加载，空闲600秒可释放，单 AI 任务并发。

| AI 操作 | 所需能力（至少一种相应实现） |
|---|---|
| restore | restoration / mask_inpaint / instruction_edit |
| remove_watermark | mask_inpaint / instruction_edit（授权图像） |
| remove_background | matting / segmentation（输出 Alpha） |
| remove_object | mask_inpaint / instruction_edit |
| replace_object / replace_background / custom | instruction_edit，或经适配器明确支持的能力 |
| upscale | super_resolution（扩展） |

AI 请求示例 `repair.json`：

```json
{
  "input":"D:/input.png","output":"D:/out.png","operation":"custom","modelId":"local-edit",
  "prompt":"删除选区内的汽车并补全道路",
  "region":{"type":"rectangle","x":500,"y":800,"width":1200,"height":900},
  "inference":{"width":1024,"height":768,"steps":8,"seed":-1,"device":"cuda:0","allowCpuOffload":true},
  "composition":{"preserveOutside":true,"contextPadding":128,"featherRadius":8,"alignment":"auto","colorMatch":true}
}
```

inference 可选参数：negativePrompt、guidanceScale、strength、sampler、分辨率、steps、seed、device。composition 参数均以当前原始像素为单位；不支持的推理参数明确报错或警告，不静默忽略。实际 seed 应随结果返回。全图策略 `native`、`resize`、`tiled`；后两者须经用户明确选择，因为可能丢失细节或产生语义不一致。

## 5. 常驻通信协议

UTF-8 JSON Lines，每条消息一行。stdin 接收命令，stdout 仅输出协议消息，stderr 输出诊断；第三方子进程输出须捕获，不能污染 stdout。单一事件写入线程保证消息完整。请求 ID 唯一，taskId 标识长任务；协议主版本不兼容时拒绝请求。每个请求返回一个确认/结果，长任务另有且仅有一个终态事件。以下示例为便于阅读的格式化 JSON，实际传输压缩为单行。

```json
{"protocolVersion":"1.0","requestId":"r1","command":"edit.run","sessionId":"s1","baseVersion":3,"parameters":{"operation":"sharpen","region":{"type":"full"},"parameters":{"amount":1.5}}}
```

```json
{"protocolVersion":"1.0","requestId":"r1","ok":true,"result":{"taskId":"t1"}}
{"protocolVersion":"1.0","event":"task.progress","requestId":"r1","taskId":"t1","sessionId":"s1","data":{"phase":"processing","message":"处理瓦片","progress":0.65,"elapsedMs":1230,"phaseElapsedMs":1100}}
{"protocolVersion":"1.0","event":"task.completed","requestId":"r1","taskId":"t1","sessionId":"s1","data":{"version":4,"dirty":true,"canUndo":true,"canRedo":false,"elapsedMs":1860,"invalidatedRegion":{"type":"full"}}}
```

事件统一包含 protocolVersion、event、timestamp（ISO 8601）、相关 requestId/taskId/sessionId（适用时）、data。上面省略部分时间字段以简化展示。同步查询返回结构化 result；失败返回 error={code,message,details,retryable}。建议错误码 INVALID_ARGUMENT、FILE_NOT_FOUND、UNSUPPORTED_FORMAT、STALE_VERSION、MODEL_INVALID、CAPABILITY_MISSING、RESOURCE_EXHAUSTED、DISK_FULL、BACKEND_FAILED、CANCELLED、IO_ERROR、INTERNAL_ERROR。

事件：engine.ready、task.started、task.phase、task.progress、task.log、task.completed、task.failed、task.cancelled、model.status、model.metrics、hardware.metrics、image.changed、history.changed、engine.shutdown。progress 为0–1或 null（未知），不要伪造百分比。阶段耗时使用单调时钟，日志含操作名、阶段、时间、路径（适用）。单次 CLI 退出码建议 0 成功、2 参数错误、3 IO错误、4 模型/后端错误、5 资源不足、6 取消、1 其他错误。

图像数据通过磁盘路径交换；preview/tile 返回 path、version、level、坐标、尺寸。缓存文件按版本隔离，前端不得读取未提交版本，使用完可释放引用。禁止 Base64 大图传输。

## 6. 硬件遥测与模型指标

硬件监控独立于算法，默认 off；支持 task（任务期）、always（常驻）。采样周期默认1000 ms，允许500–10000 ms。关闭周期监控不关闭必要的资源安全检查。前端可仅隐藏面板，或发送命令关闭采集与传输。

```json
{"protocolVersion":"1.0","requestId":"r20","command":"telemetry.configure","parameters":{"mode":"always","intervalMs":1000,"metrics":["cpu","memory","gpu","vram","disk","process"]}}
```

硬件事件 data 示例（模拟值）：

```json
{"cpu":{"usagePercent":32.6,"logicalCores":16},"memory":{"totalBytes":17179869184,"usedBytes":11693067468,"availableBytes":5486809516},"gpus":[{"index":0,"name":"NVIDIA GeForce RTX 4090","usagePercent":96,"vramTotalBytes":25769803776,"vramUsedBytes":20401094656,"temperatureC":67,"powerWatts":312}],"process":{"pid":10240,"cpuPercent":18.3,"rssBytes":509607936},"disk":{"readBytesPerSecond":124780544,"writeBytesPerSecond":24330240},"workspace":{"usedBytes":1024000,"freeBytes":100000000000}}
```

psutil 获取 CPU/RAM/进程/磁盘；nvidia-ml-py（NVML）获取 NVIDIA GPU 指标；AMD/Intel 预留 Provider。区分整机与 PIPE/AI 子进程数据，进程 CPU 百分比须注明是否按单核计。不可测返回 null。磁盘速度使用计数器差分，初次采样可为 null。遥测事件可合并/丢弃过时样本，任务终态不可丢弃；不向外部服务器上传。

模型事件 `model.metrics`：modelId、backend、operation、loadElapsedMs、inferenceElapsedMs、promptTokens、completionTokens、tokensPerSecond、currentStep、totalSteps、stepsPerSecond、secondsPerStep、imagesGenerated、inputResolution、outputResolution、seed。Token 指标仅在后端真实提供时报告；扩散模型主要用 step/s 或 s/step；ONNX 用推理耗时/吞吐，ComfyUI 用节点阶段。累计 token 按本次任务统计，若有多个语言模型阶段分别统计，未知值为 null。禁止推算虚假 token/s。

## 7. 图像存储、分块与融合

200 MB 压缩文件不等于解码内存。20000×15000 RGB8 图像约 900 MB（858 MiB），15份完整历史约 12.57 GiB，故不使用完整内存快照。

采用 pyvips/tifffile 解码至磁盘分块存储（首选原型验证 Zarr 或自定义分块文件）；SQLite 管理版本；512×512 初始瓦片，LRU 缓存默认256 MiB。先生成低分辨率预览，再后台构建金字塔；按视口读取瓦片，局部编辑仅失效相交瓦片与对应金字塔层。顺序解码格式可能需要完整磁盘转换。对位深、DPI、ICC、Alpha 保留原始工作数据；显示代理可以转换为8位 sRGB，但不得反写源数据。

算法分类：逐像素独立分块；邻域计算增加 Halo（按核半径或方法实际支撑范围），仅写核心块；全局统计先统计再执行；几何操作重建坐标和尺寸；生成式操作按 ROI 或明确策略执行。全局算法不可简单逐瓦片独立替代。马赛克以全图坐标锚定避免块边界错位。

AI 局部流程：冻结版本 → 解析选区 → 扩展上下文 ROI → Mask → 输入尺寸转换（记录映射） → 原生 mask inpainting 或语义编辑 → 逆映射、配准、质量检查 → 边缘色彩校正与羽化 → 严格选区合成 → 事务提交。

合成公式：`R=(1-M)*I+M*G`；选区外 M=0 时直接复制原始像素，避免浮点舍入及颜色转换改变数据。羽化只能发生在授权范围内。配准可尝试 ECC/SIFT 等，结构错位或置信度不足时拒绝提交或要求重新生成。删除背景以分割/抠图结果写 Alpha；如原图无 Alpha，允许改变通道结构，但保留选区外 RGB 数值并令其不透明。PNG/TIFF 无损输出可验证像素一致；JPEG 有损输出不保证解码像素相同。

## 8. 历史、事务和恢复

Command Pattern + Copy-on-Write：不同版本共享未改变像素块，SQLite 保存版本索引和会话状态。每个编辑先暂存新块，校验并持久化后原子提交版本索引；失败或取消回滚暂存数据。崩溃恢复扫描未提交事务及孤立块。保存点使用唯一版本 ID 而不是简单步数判定 dirty。撤销后新编辑清空 redo 分支，AI 重做恢复像素，不重新推理。

历史最多15个编辑事务（undo 与 redo 合计），不记录浏览/选区操作。全图编辑可能产生大量磁盘数据；默认历史预算10 GiB、工作目录20 GiB（建议值）。不足时预先报告，按明确策略清理最旧历史，禁止悄悄丢弃未保存结果。若要求始终保留15步，则空间不足应拒绝新任务。关闭会话后主动清理无引用缓存；异常会话仅保留恢复未保存编辑所必需的最小数据，按第9节回收。

工作目录：session.json、source 引用或不可变快照、blocks/、pyramid/、history/、inference/、index.sqlite。源文件外部变化应检测，保存前防止覆盖他人修改。临时文件路径需限制在工作目录内；模型及工作流只加载可信本地来源，不自动执行远程代码。

## 9. 进程与并发设计

### 9.1 生命周期与进程所有权（P0）

GUI 与 PIPE 在功能和地址空间上独立，但 GUI 启动的 PIPE 必须采用**托管生命周期**，不得成为脱离控制的后台计算服务。独立 CLI 则由自身调用方管理，不因无 GUI 而退出。

- Windows 首选 Job Object，设置 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`。GUI 的可信主进程持有唯一不可继承的 Job 句柄；PIPE 以挂起状态创建、加入 Job 后才恢复运行，避免子进程逃逸窗口。所有 CPU、IO、AI worker 及其后代均纳入 Job，不允许 breakaway；外部推理服务只有在可纳入所有权管理时才可作为首版托管后端。
- PIPE 同时监听 stdin EOF、所有者进程句柄及可选心跳；PID 必须结合创建时间或真实进程句柄校验，不能仅以 PID 判断。GUI 崩溃时 Job 关闭提供 OS 级兜底；通信断开但 GUI 仍存活时，PIPE 停止接单、取消任务并退出。心跳建议2秒，连续15秒无响应触发保护；心跳由通信线程独立发送，不受长任务阻塞。
- 若无法建立 Job 或可靠的等价进程树约束，应拒绝启动托管计算任务并报告错误，不降级为无约束后台进程。Linux/macOS 的等价实现另行验证，不承诺仅靠进程组即可覆盖所有异常场景。
- 同一会话修改串行，已提交瓦片并发读取，AI 默认单任务；模型加载卸载互斥。所有可能长时间阻塞或无法协作取消的原生算法、解码及推理在独立可终止 worker 内执行，而非主进程不可杀线程。主进程专职协议、事务和监督。

### 9.2 用户取消、强制终止及资源保护

| 操作 | 行为 |
|---|---|
| `task.cancel` | 协作取消，停止新计算，回滚暂存结果 |
| `task.terminate` | 用户明确要求时终止目标任务所属 worker 及其专属后代，释放模型资源，不终止其他实例 |
| `engine.shutdown` | 停止接单，取消运行任务，释放模型，关闭文件与数据库，清理缓存后退出 |
| GUI 强制关闭引擎 | 协议失效时由 GUI 关闭本实例 Job 或终止受控进程树，不依赖 PIPE 响应 |
| `engine.processes` | 返回实例 ID、任务 ID、进程角色、PID、创建时间、状态及可获取资源指标 |

建议取消宽限期5秒、正常退出宽限期10秒，均为可配置初始值；超时后可升级至强制终止。GUI 必须提供无需等待计算线程的强制退出入口。强制终止不保证执行 finally、atexit 或 worker 清理回调；由存活的监督者回收暂存文件，若全部崩溃则下一次启动回收。原生驱动挂起时资源释放可能延迟，报告真实状态，不宣称已释放。

任务可设置 `timeoutMs`（null 表示不限时）、资源预算及无进展告警；心跳与计算进度分离，不把长时间单步推理直接判定为死循环。内存、磁盘及显存不足时优先拒绝新任务或取消相关任务；第三方库和 GPU 显存不具备通用硬限额保证。终止前后均使用任务 ID 和进程所有权验证，禁止按进程名批量杀进程。提交点之后不能宣称已回滚；取消与提交互斥，返回实际已提交版本。

### 9.3 缓存目录、索引与清理

默认 Windows 路径 `%LOCALAPPDATA%/PIPE/cache/`，GUI 自身缓存由 GUI 独立管理（默认 `%LOCALAPPDATA%/<应用名>/cache/`）。用户可配置本地 SSD 路径；配置、日志、模型、用户源图及输出文件不得混入可清理缓存。每个引擎实例、会话、任务有独立目录和所有权记录；启动时登记实例 ID、PID、创建时间、锁及事务状态。禁止仅按文件年龄判断活跃缓存。

| 缓存类别 | 回收策略 |
|---|---|
| ROI、Mask、模型输入输出、失败任务暂存块 | 任务完成/失败/取消后释放无引用文件 |
| 预览、金字塔、瓦片及其索引 | 版本失效或会话关闭时回收，无引用时可按预算淘汰 |
| 历史块、工作像素、SQLite 版本索引及 WAL/SHM | 属于活跃编辑数据，必须先关闭句柄并确认无版本引用，不能单独删除索引 |
| 未保存编辑恢复数据 | 独立标记、最小化保留；恢复或用户确认放弃后删除 |
| GUI 显示缓存 | GUI 正常退出时释放句柄并主动删除本实例临时缓存 |

正常退出顺序：停止接单 → 取消/等待任务 → 释放 worker 与文件引用 → 关闭数据库（必要时 checkpoint）→ 删除无引用临时目录及索引 → 发送退出结果。清理失败记录路径和原因，下一次启动重试。异常退出无法保证立即删除缓存；启动扫描时获取实例锁并确认所有者已退出，回滚未提交事务、删除孤立块，保留必要恢复数据。禁止清理其他运行实例、正在使用的文件、用户图片或模型权重。路径校验须防止符号链接、junction、重解析点及目录穿越导致越界删除。

`cache.info` 返回实际绝对路径、分类字节数、可清理字节数、占用锁及恢复数据情况；`cache.clean` 支持 `scope=unused|session|recovery`、`dryRun`（默认 true）、`confirmDiscard`（默认 false）。默认仅清理无引用缓存；删除历史或恢复数据需独立明确确认且不得破坏当前版本。活跃文件跳过并报告。清理与任务/版本提交协调，返回 reclaimedBytes、skippedBytes、失败项；统计可异步执行。示例：

```powershell
PIPE.exe cache info --output-format json
PIPE.exe cache clean --scope unused --dry-run true
PIPE.exe cache clean --scope unused --dry-run false
```

新增事件 `task.terminating`、`engine.processes`（查询结果而非必需周期事件）、`cache.cleaned`、`resource.warning`；强制退出整个引擎时可能无法发送终态，GUI 以操作系统退出状态合成失败/中断提示，不伪造成功。建议工作目录总预算20 GiB，历史10 GiB；清理不足时拒绝新任务并说明可释放空间。

## 10. 扩展接口（Python 示意）

```python
from typing import Protocol

class ImageAlgorithm(Protocol):
    def describe(self) -> dict: ...
    def validate(self, parameters: dict) -> None: ...
    def execute(self, image_source, region, parameters, context): ...

class InferenceBackend(Protocol):
    def probe(self) -> dict: ...
    def validate_model(self, manifest: dict) -> dict: ...
    def load(self, manifest: dict, context): ...
    def capabilities(self) -> list[str]: ...
    def infer(self, request, context): ...
    def cancel(self, task_id: str): ...
    def unload(self): ...

class HardwareProvider(Protocol):
    def available(self) -> bool: ...
    def get_devices(self) -> list[dict]: ...
    def sample(self) -> dict: ...
    def close(self): ...
```

context 提供取消令牌、资源预算、进度/日志/指标回调；算法不得直接写 stdout 或修改会话索引。后端输出中间结果文件和真实指标，由核心统一合成、校验、提交。

## 11. 技术路线与工程结构

| 模块 | 首选 |
|---|---|
| Python | 3.11/3.12，按依赖锁定 |
| CLI / 数据校验 | argparse / Pydantic |
| 图像 IO / TIFF | pyvips / Pillow / tifffile |
| 算法 | OpenCV / NumPy / SciPy |
| 存储 | SQLite + Zarr或自定义分块 |
| 推理 | stable-diffusion.cpp、ONNX Runtime；扩展 Diffusers/ComfyUI |
| 进程通信 | subprocess、JSONL STDIO |
| 监控 | psutil、nvidia-ml-py |
| 测试 / 打包 | pytest / PyInstaller onedir（备选 Nuitka） |

```text
PIPE/
  pyproject.toml
  pipe_main.py
  pipe_engine/
    cli/          # parser, commands, server
    core/         # dispatcher, session, task, config, errors
    protocol/     # request, response, events, transport
    imaging/      # io, storage, pyramid, tiles, region, mask, compositor
    algorithms/   # registry, base, individual algorithms
    inference/    # manager, manifest, worker, backends/
    history/      # transaction, version, manager
    telemetry/    # service, metrics, providers/
  resources/     # defaults, schemas, prompts
  tests/         # unit, integration, benchmark, fixtures
  docs/
  build/
```

发行目录：PIPE.exe、_internal/、native/（libvips/codec）、backends/（可选独立组件）、models/（用户权重）、licenses/。基础包不强制安装 PyTorch/CUDA/权重。打包后在无 Python 环境的 Windows 机器验证 DLL、运行库及离线能力。后端许可证与模型授权单独核查。

## 12. 配置示例

```json
{
  "engine":{"offline":true,"threads":0,"logLevel":"info"},
  "workspace":{"maxCacheSizeMB":20480,"cleanupOnExit":true,"recoverUnsaved":true},
  "lifecycle":{"cancelGraceMs":5000,"shutdownGraceMs":10000,"heartbeatIntervalMs":2000,"heartbeatTimeoutMs":15000},
  "image":{"tileSize":512,"memoryCacheMB":256,"preserveMetadata":true},
  "history":{"maxSteps":15,"maxStorageMB":10240},
  "inference":{"defaultBackend":"stable-diffusion.cpp","defaultModel":null,"device":"auto","autoUnload":true,"idleTimeoutSeconds":600,"maxConcurrentTasks":1},
  "telemetry":{"mode":"off","intervalMs":1000},
  "composition":{"preserveOutside":true,"contextPadding":128,"featherRadius":8,"alignment":"auto"}
}
```

## 13. 实施与验收

| 阶段 | 交付物 |
|---|---|
| 1 | CLI、JSONL、任务与事件协议、模拟后端 |
| 2 | 大图 IO、磁盘分块、预览/瓦片、选区 |
| 3 | 六项核心传统工具、事务、15步历史 |
| 4 | GGUF 与 ONNX 后端、模型能力、局部合成 |
| 5 | 硬件监控、取消、异常恢复、资源预算 |
| 6 | Windows 打包、文档、GUI 集成、压力测试 |

验收：主流格式读写；200 MB 级扫描文件（不同压缩、位深及分辨率）打开/保存；局部无损像素差异为0；15步撤销重做（满足磁盘预算前提）；保存失败不损坏源文件；模型异常不影响主体；关闭遥测后不发送周期硬件数据；两类后端接入；无 GUI 独立执行；完全离线运行；取消不提交；协议与路径含中文时正确。

性能测试记录峰值 RSS/VRAM、打开首张预览时间、完整导入时间、瓦片 P95 延迟、全图处理时间、磁盘占用、模型加载和推理耗时。目标值待基准测试后冻结，不将文件体积作为唯一硬件需求依据。4090 24GB/16GB RAM 与 2080 8GB 可作为两档实验环境，不承诺任意模型均可运行。

新增 P0 验收：正常关闭 GUI 后本实例进程树退出；强杀 GUI、PIPE 或模拟 stdin 断开后无持续运行的受控 worker；模拟不响应取消的任务可由用户强制结束；强制结束期间原文件及已提交版本不损坏；两个实例并行时只终止指定实例；正常退出清理无引用索引和临时文件；异常退出后下次启动回收孤立缓存；手动清理报告实际释放量并保护活跃会话、模型与恢复数据。测试 Job 创建失败、后端派生进程、文件锁、磁盘满及进程身份复用；记录终止与回收耗时。

## 14. 待验证及设计决策

本规范是拟定设计而非已实现 API。优先验证大图随机读写、分块存储选型、模型空间配准、真实显存需求、后端进度回调与 Windows 打包。能力级工具启用是对原先仅 GGUF 门控的建议调整：生成式工具仍需合法兼容模型，ONNX 专项工具可独立启用。首版默认不联网、不集成 GUI、不追求复杂工作流与多模型并发；具体模型及许可证待实验确定。
