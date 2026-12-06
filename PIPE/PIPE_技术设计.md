# PIPE 技术设计与实现说明

适用版本为 **PIPE V0.3.3**，常驻通信协议版本为 **1.1**。

第五版色彩匹配由 `algorithms/registry.py:execute` 调用 `algorithms/color_matching.py`。外围统计按原图坐标顺序收集至多 65,536 个栅格样本，优先用选区内侧边界带，随后以相同拟合参数逐瓦片回填。羽化距离按原始掩膜和有边距的瓦片计算，透明像素不参与统计或改写。Lab 使用浮点 OpenCV 转换，保留原 IO 的 ICC 元数据策略，匹配本身以引擎读出的数值为工作空间。

AI 合成工作进程在配准和坐标映射后，以真实外部原像素和生成像素形成有限配对样本。区域和空间相关性检查排除可疑配对。每个会话最多保留一份引用，`Session.state` 只对匹配版本返回句柄和选区。后续版本获得自己的状态，撤销可回到仍有样本的版本。历史裁剪、会话缓存清理和关闭可释放样本。样本不进入崩溃恢复数据的有效引用集合。

质量判定使用独立的五分之一留出样本。鲁棒拟合每通道至少 64 内点，覆盖至少两个有 8 个内点的空间分组，最小内点率 60%，相关性阈值 0.75，最终残差上限按归一化通道为 0.06。直方图位移限制为 0.30，局部增益限制为 1/1.75–1.75，减少纸底颗粒被放大的情况。参考和选区新增饱和比例上限为 20%。质量检查失败走现有任务失败路径，回收未提交块。

本文记录当前工程的职责、数据流和实现约束。上一级的 [PIPE 技术设计原稿](../PIPE_技术设计.md)（v1.1）保留原有目标与阶段计划。命令调用和例子见[使用指南](README.md)，协议宿主的接入步骤见[集成说明](docs/README.md)。

## 目标和边界

PIPE 面向大图的本地、可脚本化编辑。CLI 和 GUI 共用一个引擎，图像像素经磁盘路径传递，引擎主进程登记图像快照，由调用方决定何时采用。传统编辑和局部 AI 合成按原图坐标保留选区外像素。无损保存、撤销、进程被终止和异常恢复均以已提交像素版本为边界。

运行形态包括 Windows x64 单次 CLI、常驻 STDIO 服务与 Windows Forms 参考 GUI。源码入口为 [pipe_main.py](pipe_main.py)，由 `cli.parser.main` 构造命令和选项。CLI 的文件编辑流程是导入、计算、保存、释放临时会话。常驻模式导入一次，后续调用以 `sessionId` 和 `baseVersion` 定位图像与版本。

```mermaid
flowchart LR
    Client["CLI / GUI / 脚本"] --> Gate["argparse / JSONL"]
    Gate --> Core["Dispatcher / Task / Session"]
    Core --> Image["图像工作进程 / 显示工作进程"]
    Core --> Infer["ONNX 持久工作进程 / 每任务 sd-cli"]
    Core --> DB["SQLite 版本与保存点"]
    Image --> Blocks["磁盘像素块与预览缓存"]
    DB --> Blocks
    Core --> Telemetry["硬件采样与任务事件"]
    Telemetry --> Gate
```

## 功能与实现映射

| 目的 | 关键实现 | 重要参数或协议 |
| --- | --- | --- |
| 让文件命令与 GUI 共享参数和错误 | `cli.parser` 解析 CLI，`protocol.request` 校验 JSONL，`core.dispatcher.Dispatcher.run` 分发，`core.errors` 统一错误 | 公共 CLI 选项，`protocolVersion`、`requestId`、`sessionId`、`baseVersion` |
| 打开大图并尽快显示预览 | `Session.open` 先出源预览，再由 `native_worker` 解码分块；`Pyramid` 管理显示 PNG | `page`、`image.tileSize`、`maxWidth`、`maxHeight`、`level/col/row` |
| 在原图坐标执行传统处理 | `parse_region` 验证区域，`algorithms.registry.execute` 选择运算并写暂存块 | 六项操作的参数与默认值由 `edit.describe` 发布 |
| 识别本地模型权重 | `weight_files.inspect` 读取权重头与张量签名，`manifest.parse` 和后端完成校验 | `model.inspect_file`、`model.add`、`model.validate` |
| 支持可撤销的局部 AI | `Models.ai/generate` 选择后端、补边并裁回原坐标，`compositor` 验证对齐并按选区合成 | `modelId/manifest`、`inference`、`composition`、`AI_ALIGNMENT_FAILED` |
| 管理快照与恢复检查点 | `Snapshots.add/retain/mark_saved` 管理 SQLite 快照和块引用 | `image.retain`、`retainVersions`、`version/savedVersion/dirty` |
| 监督资源与故障 | `Task` 维护任务与提交锁，`ProcessTree` 管理工作进程，`Cache` 管理孤立数据 | `timeoutMs`、`memoryLimitMB`、心跳、`cache.clean` |
| 提供实时硬件状态 | `Telemetry` 调度，`Sampler` 获取计数，`Nvidia` 封装可选 NVML | `off/task/always`、`intervalMs`、`metrics` |
| 发行和接入参考 | PyInstaller onedir 构建 `PIPE.exe`，C# 构建 `PIPE-GUI.exe` | 构建 `-DistPath`、`-WorkPath` 与 GUI `--smoke` |

## 协议、任务和进程边界

常驻服务以 UTF-8 JSONL 输入和输出，stdout 由一个写线程统一写出。请求 ID 在单次连接内唯一。当前接受形如 `1.<数字>` 的协议版本，输出协议为 `1.1`。每个长任务先返回 `taskId`，随后发送开始、阶段、进度或日志及一个终态。任务计时采用单调时钟，事件时间戳为 UTC。后端未提供可量化进度时 `progress` 为 `null`。机器可读错误包含 `code`、`message`、`details` 和 `retryable`。

`Dispatcher` 按实例串行调度业务命令，状态查询、心跳、取消、终止和遥测配置由协议读取循环直接响应。图像导入、传统编辑、AI 合成与编码通过短生命周期图像工作进程执行。图像金字塔的预建使用独立后台工作进程，视口瓦片与常驻预览可复用显示工作进程。显示请求与编辑请求目前共享业务队列。主进程通过工作文件传参并读取结果，仍掌管版本索引和发布目标文件。ONNX 的模型会话在持久子进程内，SD CLI 由各推理任务独立启动。

Windows 托管模式下，GUI 创建禁止脱离的 Job Object，先把挂起的 PIPE 加入 Job 后再恢复主线程。引擎校验 GUI PID、进程创建时间和自身 Job 成员关系。每个可终止的工作进程树可在额外的 Job 中运行。显式取消只在提交前接受，工作等待循环检查取消或超时。强制终止关闭任务的 Job，结束其中的后代。提交锁保证取消结果与最终状态一致。正常请求 `engine.shutdown` 时停止接单、取消和等待，超出关闭宽限期后尝试终止，最后发送 `engine.shutdown` 事件。托管 stdin EOF 走关闭路径，脏会话可保留供恢复。开启心跳时，心跳超时可由独立监督线程结束引擎。

参考 GUI 负责启动、预览、传统编辑示例、另存、撤销重做、资源查询和任务控制。ImageEdit-lite 通过 JSONL 使用同一引擎的编辑、模型与监控接口。真正的进程所有权由 Windows 句柄决定，PID 与创建时间用来校验和报告。

## 图像 IO、显示与帧内坐标

`io.load(path, page, access)` 通过文件头识别 JPEG、PNG、TIFF/BigTIFF、WebP 和 BMP。libvips 执行主要解码，BMP 使用 Pillow 整图读取。多页 TIFF 按从 0 开始的 `page` 读取单页，EXIF 方向归一化后坐标才对外公布。图像属性包括尺寸、通道、位深、色彩空间、DPI、页数及估算解码字节数。

`io.import_blocks` 按条带解码并形成默认 512×512 的块。 `BlockStore.put` 用像素内容、形状与类型计算摘要，写出不可变块并刷新。不同版本可复用相同块。`BlockStore.read` 从原图坐标组合像素，内存 LRU 受 `image.memoryCacheMB` 控制。源预览可在完整导入前通过阶段事件返回路径。普通 `image.preview`、`image.tile` 查询已提交版本或直接从文件生成显示数据。`Pyramid` 以子瓦片或像素块摘要等信息构造缓存键，允许局部编辑后共享内容未变的显示块。显示代理输出 PNG，必要时把高位深转换为 8 位显示。

选区以左上原点、x 向右、y 向下。 `rectangle` 用半开区间。 `polygon` 至少有三个不重复、非共线顶点，禁止越界、自交或重叠边。 `mask.polygon_mask` 为局部窗口计算二值掩膜并包含边界。省略选区表示全图，裁剪只接受全图或矩形。

保存时先检查覆盖选项和源文件身份，在输出目录创建临时文件，再由工作进程按条带组装原始像素缓冲，编码并重新解码验证尺寸、数据类型及 Alpha。主进程在提交锁内原子发布输出，覆盖源文件时再次检查身份。多页源只允许输出另一个单页文件。支持格式范围、压缩和元数据策略见[使用指南](README.md#图像参数与示例)。

## 传统工具与版本提交

| 工具 | 算法与实现要点 | 关键参数 |
| --- | --- | --- |
| 锐化 `sharpen` | 高斯模糊后提取高频差，用邻域 halo 保持相邻瓦片连续 | `amount=1`、`radius=1.5`、`threshold=0` |
| 对比度 `contrast` | 线性以中间灰阶为中心；CLAHE 先在全图网格统计，再插值映射 | `factor=1`、`method=linear/clahe` |
| 色彩平衡 `color_balance` | RGB 通道独立增益，Alpha 保持原值 | `red/green/blue=1` |
| 降噪 `denoise` | 双边、中值、高斯、NLM 分别使用对应 halo 和强度解释 | `method=bilateral`、`strength=10` |
| 裁剪 `crop` | 用选区原点重建画布与块坐标 | `region`；算法参数为空对象 |
| 马赛克 `mosaic` | 从原图左上角对齐块网格，块均值只覆盖选区内像素 | `blockSize=16` 原图像素 |

会话编辑读取 `baseVersion` 指定的输入快照，成功时登记独立候选快照。GUI 通过 `image.retain` 指定恢复检查点和全部仍需保留的快照，PIPE 原子更新块引用并回收无引用数据。GUI 决定历史顺序、保留步数与分支。`dirty` 由所查快照和保存点比较。处理失败或取消时清理未引用块，保留既有快照。适用位深、范围和函数详见[传统算法模块](pipe_engine/algorithms/README.md)。

## 模型能力、推理与局部合成

本地模型清单描述文件路径、后端、架构、适配配置和能力。 `manifest.parse` 检查声明和文件，声明的能力须属于适配配置的能力集合。 `model.validate` 针对 ONNX 加载图并检查张量签名，针对 stable-diffusion.cpp 检查组件和 SD CLI 参数。 `Models.ai` 根据操作所需能力选择已注册或直接由清单指定的模型。传统工具始终独立可用。

`model.inspect_file` 接收 `parameters.input`，CLI 对应 `model inspect_file --input PATH`。该接口识别受支持的 GGUF 或 safetensors 主权重，检查文件头、张量签名和组件完整性。已随包注册的默认权重返回 `existingId`，其他已识别权重返回可用于注册的 `manifest` 描述。ImageEdit-lite 持久化内部清单，再调用 `model.add` 注册。自动识别覆盖 FLUX.2 Klein 4B、9B 及兼容的完整微调权重，以及符合适配约定的完整 Stable Diffusion 检查点。GUI 可用 `configure: true` 获取清单草案并补齐组件。内置 4B 使用 Qwen3 4B 与 FLUX.2 VAE，9B 需要 Qwen3 8B 与适配的 VAE。LoRA 的安装与加载以所选后端、基础模型和张量兼容性为准。

ONNX 使用 CPU provider，接受单输入、单输出和批量为 1 的 RGB 浮点张量。布局为 `NCHW` 或 `NHWC`，输入值为 0–1。 `rgb` 配置返回同尺寸 RGB，`matte` 返回同尺寸单通道概率。持久进程按需要加载，默认 600 秒空闲后释放；同一引擎一次复用一个已加载模型。stable-diffusion.cpp 提供 `flux2-klein`、`img2img`、`inpaint` 适配。FLUX 使用参考图，普通图生图使用初始图，修补配置另传二值掩膜。每个任务启动本地 `sd-cli` 并写入诊断日志。

### 原像素推理与提交

1. 核对 `baseVersion`，在图像边界内外扩选区得到上下文框。按原图整数坐标读取像素并栅格化掩膜，凹口跟随多边形边界保留。上下文框最多 16 Mi 像素。
2. 保留上下文内的所有原像素，按后端输入约束居中补边。修补适配传入的掩膜在补边区域置零。stable-diffusion.cpp 默认把各轴向上取整到 16 的倍数，范围为 64–2048。请求尺寸或 ONNX 固定签名必须容纳原像素范围。
3. 比较模型实际输入和输出尺寸。两者相等时，按补边偏移裁回原像素范围。尺寸不符时任务失败，不生成候选快照。
4. 局部自动配准以选区边界及凹口附近的多个纹理块为锚点，优先接受原坐标。当原坐标未通过时，用平移模式 ECC 尝试最多 8 像素的位移。候选位移要覆盖选区并通过各局部锚点复核。上下文不足或无法对齐时返回 `AI_ALIGNMENT_FAILED`，`details.reason` 区分 `insufficient_context` 和 `different_geometry`。ImageEdit-lite 收到可重试错误时，在同一已提交版本上重新生成一次。
5. 按掩膜合成，羽化仅发生在授权区域内，默认 stable-diffusion.cpp 为 4 像素，ONNX 为 0。选区外沿用原像素。抠图为原本没有 Alpha 的 RGB 图增加 Alpha 时，外围不透明且 RGB 原值保留。结果登记为快照，由调用方决定是否提交。

`model.metrics` 中的 `sourceResolution` 表示补边前的原像素上下文尺寸，`inputResolution` 和 `outputResolution` 表示实际模型尺寸。模型指标随推理结束发出，任务成功终态携带候选快照。局部上下文默认 16 px，`contextPaddingUnit` 支持 `px` 和 `percent`。百分比按外接矩形宽高分别计算每侧外扩量，并向上取整。外扩框裁到图像有效范围，模型尺寸超限时拒绝请求。选区、羽化和授权范围按原始选区计算。

`alignment=auto` 为默认值，`none` 跳过配准与锚点验证，尺寸检查、去补边和遮罩仍执行。`composition.enableFeather=false` 时按原选区掩膜硬边回填。`preserveOriginalStyle=true`（默认）时，stable-diffusion.cpp 将 PIPE 保真提示词与编辑指令合并。图像输入型 ONNX 不接收提示词。局部选区若没有可用锚点，`auto` 拒绝回填。覆盖整图的编辑使用原坐标。后端未提供的 token 和步骤指标以 `null` 表示。 [模型模块](pipe_engine/inference/README.md) · [适配器](pipe_engine/inference/backends/README.md)

### V0.3 本地推理验证

使用 RTX 4060 Laptop GPU 和工作区的 FLUX.2 Klein 4B 权重。两张样图分别用同一输入、选区、种子 42 和 4 步推理对照。在默认 16 px 外扩下，有无保真提示均为 2/2 通过配准。按羽化后选区内侧 4 px 色差均值（8 位 RGB 绝对误差）计算，参考图从 133.08 变为 134.99，街景从 9.10 变为 9.29。参考图在 128 px 有保真提示时也通过，色差为 132.50。本组样本未显示保真提示带来的接缝改善。

另以 64 px 外扩测试关闭 ECC 的真实局部编辑。选区外像素逐值一致，所测整卡显存峰值约 4.76 GiB。该数值来自本次设备和样图。

## 缓存、恢复与资源保护

`engine-<实例ID>` 包含 `lease.lock`、`owner.json`、任务工作目录及独立的 `session-*`。会话保存像素块、显示缓存、SQLite 索引与 `session.json`。同目录的 `model-registry.sqlite` 位于引擎实例目录之外。启动扫描和显式清理使用工作区维护锁，按 PID 与创建时间校验所有权，跳过活跃租约；目录清理检查符号链接与重解析点。异常退出后的脏会话保留成 `recovery-<恢复ID>`，保留最后一个由调用方确认的检查点、其块引用及必要会话信息。 `session.recover` 取得新会话 ID。回收报告给出可清理、跳过和实际回收字节以及失败原因。选择 `scope=recovery` 且实际删除时需要明确确认。

工作区预算按当前实例占用及即将新增的块或编码缓冲检查，保留的快照计入同一预算。内存预算以工作进程树的 RSS 采样触发任务停止。显存硬件数据由 NVML 获取，后端支持的预算通过相应参数传入。资源异常用 `RESOURCE_EXHAUSTED` 或 `DISK_FULL`，超时用 `TIMEOUT`，同时报告可获得的诊断。CPU 和磁盘速率通过相邻采样的计数差得到。实时监控模式与任务预算彼此独立。

`hardware.metrics` 提供系统 CPU、内存、GPU、显存、进程、磁盘速率和工作区采样。ImageEdit-lite 以趋势图显示这些数据。采样模式和间隔可通过 `telemetry.configure` 即时更新，性能与预算配置在引擎重启后加载。

## 配置与预算

配置文件为 UTF-8 JSON。全局 CLI 选项覆盖对应配置。请求 JSON 对同名文件命令参数有优先权。任务内存预算与全局预算同时设置时取较小值。二进制容量字段保留现有名称中的 `MB`，按 MiB 换算。

| 配置段 | 字段、默认值与范围 |
| --- | --- |
| `engine` | `offline=true`、`threads=0`、`logLevel="info"`、`memoryLimitMB=0`（不设 RSS 上限）。 |
| `workspace` | `maxCacheSizeMB=20480`（整数至少 1）、`recoverUnsaved=true`。 |
| `image` | `tileSize=512`（16–2048）、`memoryCacheMB=256`（非负整数）、`preserveMetadata=true`。 |
| `inference` | `defaultModel=null`、`idleTimeoutSeconds=600`（正整数），模型自己的默认参数写在清单。 |
| `composition` | 参考 `preserveOutside`、`contextPadding`、`featherRadius`、`alignment`、`colorMatch` 的[参数说明](README.md#ai-推理和模型管理)。后端选择决定缺省值。 |
| `telemetry` | `mode="off"`、`intervalMs=1000`（500–10000）；`metrics` 缺省为 CPU、内存、GPU、显存、磁盘、进程、工作区。 |
| `lifecycle` | `shutdownGraceMs=10000` 用于关停，`heartbeatTimeoutMs=15000` 用于已启用的心跳，两者均为正整数。 |

```json
{
  "engine": {"offline": true, "threads": 2, "logLevel": "info", "memoryLimitMB": 1024},
  "workspace": {"maxCacheSizeMB": 20480, "recoverUnsaved": true},
  "image": {"tileSize": 512, "memoryCacheMB": 256, "preserveMetadata": true},
  "inference": {"defaultModel": null, "idleTimeoutSeconds": 600},
  "telemetry": {"mode": "task", "intervalMs": 1000, "metrics": ["cpu", "memory", "gpu", "process"]},
  "lifecycle": {"shutdownGraceMs": 10000, "heartbeatTimeoutMs": 15000}
}
```

## 实测与适用范围

- 集成测试覆盖传统工具、JSONL、选区外像素一致、15 步撤销重做、ONNX、真实 FLUX 小图、硬件采样、强制结束、实例隔离和恢复。约 200 MiB TIFF 与 BigTIFF 样本无损往返像素差异为 0。 [基准记录](tests/benchmark/README.md)
- V0.3 支持无符号 8 位和 16 位灰度图（含灰度加透明通道）直接参与 AI 编辑。推理时将灰度值复制到 RGB 三通道。彩色结果提交为 RGB/RGBA，选区外的 RGB 值均等于原灰度值，原有透明通道保留，并使整图缓存失效。抠图保留灰度值，只合成透明通道。撤销可回到原灰度版本。
- 0.2.1 的凹多边形改色实测中，原像素上下文为 597 × 564，FLUX 模型输入和输出均为 608 × 576。逐像素核验显示凹口和选区外的变化像素数为 0。单元及集成测试覆盖补边裁回、可修正的小位移、局部结构重绘拒绝和同尺寸 ONNX 回填。
- Windows 发行包含 Python 运行时与 libvips 等依赖，本机仅保留系统 PATH 验证过 CLI、ONNX 探测及 GUI 托管启动和正常关闭。干净、断网 Windows 主机验收仍待实测。 [构建说明](build/README.md)
- BMP 整图解码的资源特性与其他格式不同。模型适配以当前配置和张量约定为边界，GGUF 的真实硬件测试覆盖本地 FLUX 预设。常驻显示与编辑仍采用同一实例业务队列。

## Windows 发行产物

独立引擎发行目录为 `dist/0.3.3/PIPE/`，包含运行时、参考 GUI、后端与默认模型。ImageEdit-lite V1.1.3 的 Windows x64 ZIP 内含 PIPE V0.3.3 和配套权重。版本化引擎的构建命令见[构建说明](build/README.md)。发行根目录保留当前版本，配置、会话和其它运行数据按原用途归档。

## 模块导航

[CLI](pipe_engine/cli/README.md) · [协议](pipe_engine/protocol/README.md) · [核心](pipe_engine/core/README.md) · [图像](pipe_engine/imaging/README.md) · [算法](pipe_engine/algorithms/README.md) · [快照](pipe_engine/history/README.md) · [推理](pipe_engine/inference/README.md) · [遥测](pipe_engine/telemetry/README.md) · [资源](resources/README.md)
