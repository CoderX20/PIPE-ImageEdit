# ImageEdit-lite — 功能与技术设计

> 版本：V1.1.3 · 2026-12-06 · 实现版

V1.1.3 配套 PIPE V0.3.3。AI 编辑面板独立控制保真提示词、ECC 和羽化，默认均勾选。模型管理使用只读表格显示注册模型和静态检查状态，支持逐个添加、编辑、注销及配置兼容 LoRA。默认随包模型为 FLUX.2 Klein 4B。
> 平台：Windows x64；C# / WPF / .NET 10 LTS  
> 基线：《小型图像处理软件_功能设计.md》V1.1、《PIPE_技术设计.md》V1.1，以及后续便携式发行约定。

## 1. 产品定位与范围

ImageEdit-lite 是面向普通用户、扫描档案与日常办公的本地图片编辑器。lite 指交互与功能边界轻量，而非承诺 AI 模型体积小。采用单窗口、单图像、无复杂图层设计。所有业务像素计算交给独立 PIPE（Python Image Process Engine），GUI 仅负责展示、交互、命令组织及客户端资源控制。

### 1.1 强制要求（P0）

- 无模型、无网络、无兼容 GPU 时传统工具仍可使用。
- 支持约 200 MB 扫描图像，按解码尺寸和位深进行资源评估；视口瓦片渲染，不在 GUI 中解码完整大型原图。
- 全图（默认且无边框）、矩形、多边形选区；局部无损编辑保护选区外像素。
- 最近 15 步编辑历史由 ImageEdit-lite 管理，浏览与选区操作不进入历史。
- 多模型、多推理后端，按实际能力启用 AI 功能；提供默认模型配置预设。
- 任务进度、实时步骤、耗时、模型指标和可选硬件监控；用户始终能取消或强制停止计算。
- GUI 与 PIPE 进程独立，但 GUI 启动的进程树必须受 OS 级所有权约束。
- ZIP 解压即用，运行时、引擎、模型、配置、缓存和日志集中在应用目录；退出主动清理无引用缓存，异常重启补偿回收。
- 不注册系统服务、不要求管理员权限、不主动写入注册表、不默认自动联网下载。

### 1.2 范围与变更说明

首版不做图层、画笔绘画、账号、云端同步、Agent、插件市场、多文档工作区。提交前 AI 候选预览、更多算法、批处理列为 P1；若 PIPE 已支持，可在不影响主线的条件下提前接入。

## 2. 技术路线

| 模块 | 选型 | 说明 |
|---|---|---|
| GUI | WPF、C#、.NET 10 LTS | Windows 原生桌面，自包含发行 |
| UI 架构 | 轻量 MVVM、CommunityToolkit.Mvvm | ObservableObject、RelayCommand / AsyncRelayCommand；不引入大型 UI 框架 |
| 依赖组织 | 手工组合根或 Microsoft.Extensions.DependencyInjection | 单一组合入口，避免 Service Locator |
| 图像显示 | 自定义 FrameworkElement + DrawingVisual、BitmapSource | 分块、矩阵变换、矢量选区；不依赖 WebView |
| 通信 | STDIO + UTF-8 JSONL、System.Text.Json | 异步收发，协议适配与业务分离 |
| 并发 | Task、CancellationToken、Channel、Dispatcher | 后台 I/O，主线程只更新 UI |
| 进程 | Win32 CreateProcessW、Job Object、SafeHandle | 挂起启动、归属绑定、异常自动回收 |
| 文件交互 | WPF OpenFileDialog / SaveFileDialog | 禁止擅自覆盖；用户授权保存 |
| 配置 | JSON + 原子替换 | 相对路径可迁移；GUI 与 PIPE 配置分别管理 |
| 日志 | 轻量滚动文件日志 | 限额，默认不记录完整 prompt / 图像内容 |
| 测试 | xUnit、模拟 PIPE、Windows 集成测试 | 不以真实 AI 模型作为单元测试依赖 |
| 发布 | win-x64 Self-Contained 文件夹 + ZIP | 不使用单文件自解压，不默认裁剪 WPF 运行时 |

不在 C# GUI 中引入 Python.NET、OpenCV、PyTorch 或独立像素历史系统。显示用 WIC 解码小瓦片不属于业务编辑。GPU 计算、模型加载与实际图像输出仍归 PIPE。

## 3. 总体架构与职责

```mermaid
flowchart TD
    V[WPF Views / ImageViewport] --> VM[ViewModels]
    VM --> APP[Application Services / Editor State]
    APP --> CLIENT[PIPE Client / Protocol Adapter]
    APP --> PROC[Process Supervisor / Job Object]
    APP --> PATH[Portable Paths / Settings / GUI Cache]
    CLIENT <-->|JSONL stdin stdout| PIPE[PIPE.exe]
    PROC --> PIPE
    PIPE --> WORK[CPU / IO / AI Workers]
    PIPE --> DATA[(data/sessions and cache)]
    V -->|read-only preview and tiles| DATA
    PATH --> DATA
```

| 层 | 职责 | 禁止事项 |
|---|---|---|
| Presentation | XAML、交互、绘图、绑定 | 直接启动进程、读写引擎索引 |
| Application | 用例编排、编辑器状态、任务、导航和对话决策 | 执行真实像素算法、伪造版本 |
| Domain/Contracts | 编辑区域、图像元数据、任务状态、协议中立接口 | WPF 控件、文件系统依赖 |
| Infrastructure | PIPE 通信、Win32 进程、配置、缓存、日志 | 直接操纵视图 |
| PIPE | 图像 IO、算法、模型、会话、快照与资源事件 | 依赖 GUI 框架 |

依赖方向：Presentation → Core；Infrastructure → Core；App 组合根注入具体实现。协议 DTO 与 UI ViewModel 分离。PIPE 提供图像快照、保存点和模型能力。GUI 保存当前快照、撤销和重做状态以及视口和参数。所有服务生命周期由 App 管理。

## 4. UI 简述

```text
┌ ImageEdit-lite — D:\\images\\scan.tif * ────────────────────────────┐
│ 文件  编辑  视图  工具  设置  帮助                                │
│ 打开 保存 另存为 撤销 重做     −  25%  + 适应窗口 100%            │
├────────┬─────────────────────────────────────┬───────────────────┤
│ 浏览   │                                     │ 传统工具          │
│ 矩形   │                                     │ 锐化 / 对比度     │
│ 多边形 │           图像视口 / 瓦片           │ 色彩 / 去噪       │
│ 清除   │          选区独立矢量覆盖层         │ 裁剪 / 马赛克     │
│        │                                     │ AI 快速工具       │
│        │                                     │ 修复 / 去水印     │
│        │                                     │ 选区外扩与 ECC    │
│        │                                     │ 参数 / 自定义指令 │
│        │                                     │ [开始编辑]        │
├────────┴─────────────────────────────────────┴───────────────────┤
│ 当前任务 / 当前步骤 / 已用时  [进度] [取消] [强制终止]           │
│ 实时日志（可折叠）                                                │
│ 模型监控（可折叠） / 硬件监控（默认关闭）                          │
├──────────────────────────────────────────────────────────────────┤
│ 图像尺寸 | 位深 | DPI | 缩放 | 模型状态 | 引擎状态                 │
└──────────────────────────────────────────────────────────────────┘
```

主窗口使用 Grid、DockPanel、GridSplitter；中央画布始终优先分配空间，右侧工具区域可滚动，底部日志及监控可折叠。采用系统字体、常规 WPF 控件、统一浅色资源字典（深色可后续增加），不制作复杂自绘窗口。默认全图不绘制矩形，只有显式选区才显示边框。透明区域使用棋盘格。标题栏显示完整当前文件路径与 `*`；长路径视觉省略时可通过提示或图像属性查看完整路径。

设置窗口分为通用、模型、性能、监控、资源与缓存；运行任务管理从底部或菜单进入。错误提示简短说明原因、建议操作，并允许展开诊断。键盘焦点清晰，按钮有文字或 Tooltip，危险操作不只依赖颜色提示。

## 5. 功能模块详细说明

### 5.1 文件管理与会话

| ID | 功能 | 行为与实现 |
|---|---|---|
| F01 | 打开 | 文件对话框或拖入；检查未保存状态，调用 image.open；先显示预览，再加载瓦片 |
| F02 | 保存 | image.save；仅成功后更新保存点与标题；失败保留 dirty |
| F03 | 另存为 | 选择格式、路径、质量、压缩参数；image.save_as 成功后切换路径 |
| F04 | 关闭/退出 | 存在任务时先取消或等待；未保存时保存/放弃/返回；完成清理 |
| F05 | 图像属性 | image.info：宽高、文件大小、位深、色彩空间、DPI、页数 |
| F06 | 撤销 | Ctrl+Z；选中前一个已提交快照 |
| F07 | 重做 | Ctrl+Y 或 Ctrl+Shift+Z；重新选中已有快照 |

支持 JPEG/JPG、PNG、BMP、TIFF/TIF、WebP；BigTIFF 纳入能力测试。多页 TIFF 指定页打开，单页保存不得静默覆盖多页原件。GIF 静态帧为可选。尽量保留 DPI、ICC、位深、Alpha 等；格式不支持时提示。透明图保存 JPEG 时选择填充色或改为 PNG；不将有损输出宣传为选区外像素完全一致。

打开新文件前处理旧图未保存状态；若新文件打开失败，尽量保留旧会话（若实际 PIPE 仅允许一个会话，则明确提示旧会话已关闭，不伪造恢复）。源图被其他程序修改时保存前由 PIPE 检测，提示另存或明确覆盖。GUI 不直接覆盖图像。保存可能使用目标目录内的短期临时文件，以支持同卷原子替换；这是用户授权输出路径的必要例外，失败后应清理并报告残留。

### 5.2 大图浏览

| 功能 | 操作 |
|---|---|
| 平移 | 浏览模式鼠标拖拽、方向键；选区模式 Space+拖拽 |
| 缩放 | 鼠标滚轮、+/-、工具栏按钮 |
| 适应窗口 | 保持宽高比居中 |
| 100% | 定义为 1 原图像素对应 1 设备像素，考虑 WPF DPI |
| 信息显示 | 原始分辨率、缩放、鼠标图像坐标（可选） |

方向键、加减键仅在画布焦点时响应，不抢占文本输入。拖动只更新变换，不每帧请求引擎。视口变化经合并/节流后请求可见瓦片及少量外围预取。任务执行期间可以浏览当前已提交版本。图像显示不计入撤销历史。

### 5.3 编辑范围

| 模式 | 行为 |
|---|---|
| 全图 | 默认；不绘制选框；任务提交时序列化 type=full |
| 矩形 | 鼠标按下拖动释放；可调整边界 |
| 多边形 | 逐点添加，双击或 Enter 闭合；Esc 放弃未完成绘制 |
| 清除 | 返回全图默认 |

选区坐标基于当前版本原始像素空间，左上原点，x 向右、y 向下。矩形半开区间，边界量化 floor(min)/ceil(max) 并限制到图像尺寸；多边形至少三个非共线点，拒绝自交和越界。GUI 不分配完整 Mask。编辑请求包含 baseVersion，PIPE 再校验。裁剪允许矩形或全图；全图裁剪为无变化，不产生历史，若引擎行为不同须协商。几何变化后清除选区；尺寸未变的局部编辑可保留。选区绘制尚未闭合时禁止提交，不误当全图。

### 5.4 传统快速编辑工具

| 工具 | operation | 参数与交互 |
|---|---|---|
| 边缘锐化 | sharpen | amount、radius、threshold；强度滑块、半径输入 |
| 对比度增强 | contrast | factor、method=linear/clahe |
| 色彩通道 | color_balance | red/green/blue 系数 |
| 局部去噪 | denoise | method、strength；按方法显示适用参数 |
| 裁剪 | crop | 矩形范围、输出尺寸提示、确认 |
| 马赛克 | mosaic | blockSize；以原图像素为单位 |

传统工具注册表提供稳定 operation、分类路径、中文名、英文名和关键词。工具树支持递归分类与独立滚动，搜索保留匹配项的祖先，清空时恢复此前的展开状态。参数草稿按工具保存，分类或当前不可见的工具无法执行。

参数面板通过 `edit.describe` 获取范围、默认值、选区和位深，支持恢复默认。色彩调整包含基础 RGB 增益、Lab、局部均值与标准差、鲁棒线性和直方图匹配。强度以百分比显示，外围距离、羽化以原图像素计。旧引擎不支持的工具会提示版本限制。鲁棒算法需要有效的 AI 上下文，应用前按当前版本和选区检查句柄。点击「应用编辑」才提交，沿用传统编辑的取消和撤销重做。

### 5.5 AI 快速工具与自定义指令

AI 面板显示传统色彩匹配入口提示。AI 编辑成功后，可用的上下文句柄随当前版本返回，供用户手动进行色彩调整。

| 功能 | operation | 门控与效果 |
|---|---|---|
| 修复图像 | restore | 修复/掩膜/语义编辑能力，补全破损 |
| 去除水印 | remove_watermark | 适用的局部修复能力，仅编辑有权处理的图片 |
| 自定义指令 | custom | instruction_edit 能力，非空多行提示词 |

模型未配置或无适用能力时对应按钮置灰，解释缺失原因并提供设置入口。GGUF 文件存在不等于可用；允许 ONNX 等专项模型独立启用对应功能。模型预设可提供组件路径模板、后端及默认参数，不代表权重已经随包发行。模型加载及任务期间禁用重复提交。GUI 提供快速工具的操作指令，PIPE 添加保真约束并执行推理；GUI 不直接调用模型后端。

局部编辑提交 region、baseVersion、modelId、operation、prompt（自定义）以及受支持参数。PIPE 负责 ROI、上下文、遮罩、模型推理、配准与回填。选区外扩支持 px 和 %，默认 16 px，百分比按选区外接矩形宽高分别计算每侧距离并向上取整。全图跳过外扩。ECC 默认开启，可手动关闭后按原始坐标映射。外扩与 ECC 选项在当前应用会话内有效，重启恢复默认。默认 preserveOutside=true，融合范围不超出授权区域。超出模型输入能力时提示缩小选区或外扩范围。扫描档案、文字和图纸 AI 修复可能产生虚构细节，应提示检查。

传统编辑和 AI 编辑共用提交入口。成功结果通过 `image.retain` 选中并登记历史，失败、取消与过期结果保留现有图像和历史。撤销后成功提交新编辑时丢弃重做分支，打开新图或恢复图像时重建历史。通用「自定义指令」支持文本模型的背景编辑。

### 5.6 模型与软件设置

- 模型：使用 model.list 查询名称、规模、路径与静态状态。添加、编辑、删除通过单模型配置表单或确认框立即保存。管理表格的选中行独立于正在使用的 AI 模型。注销仅移除注册配置。
- 性能：CPU 线程 auto、GUI 瓦片缓存建议 128 MiB、PIPE 内存缓存建议 256 MiB、GUI 历史可设置为 0–15 步。
- 模型空闲自动卸载建议 600 秒，手动卸载始终可见；不在运行任务时直接切换模型。
- 监控：off/task/always；间隔 500–10000 ms，默认 1000 ms；面板隐藏与停采集是不同动作。
- 资源：实际根目录、GUI/PIPE 缓存路径及占用，磁盘余量、清理、任务管理、引擎重启。便携模式不默认开放外部缓存路径，以保证删除目录即可清除应用管理数据。
- 通用：离线模式、界面语言（首版中文）、日志详情；配置只写应用目录，不修改全局环境。

### 5.7 任务、进度与日志

打开、保存、编辑、模型加载、缓存扫描等耗时操作统一任务面板。显示操作名、当前阶段、已用时、阶段耗时、实际进度。未知进度使用不确定动画，不伪造百分比。日志按时间顺序显示，支持复制及清空显示，不影响文件日志；建议 UI 环形缓冲 1000 条，每 100ms 合并更新。敏感 prompt 默认不写持久日志。

用户取消或强制停止入口独立于遥测开关；确认任务已终止后才显示已终止。失败保留上一个已提交版本；若实际已提交则展示真实版本而非宣称回滚。后台耗时由 PIPE 单调计时数据为准，GUI Stopwatch 仅辅助等待显示。

### 5.8 模型与硬件监控

模型面板显示当前操作、模型名、后端、设备、加载和推理耗时、输入/输出分辨率。LLM 若报告真实输入/输出 Token、Token/s 则显示累计值；扩散模型显示 Steps、s/step 或 steps/s；ONNX 显示耗时与吞吐；工作流显示节点状态。不可测显示 N/A，禁止将扩散采样步数转换为假 Token。

硬件面板默认关闭，可隐藏或停止采集。显示 CPU/RAM、GPU/VRAM（按设备）、温度/功耗、PIPE/worker 进程资源、磁盘 I/O 与缓存容量。区分整机和进程数据；不要把整机 GPU 使用率标注为某任务专属。图表首版用简单进度条及数值；数据仅本地传输。关闭周期采样不关闭资源安全检查。

## 6. 状态管理与命令使能

| 编辑器状态 | 可操作项 |
|---|---|
| EngineStarting | 设置、取消启动/退出 |
| NoImage | 打开、设置、帮助 |
| Opening | 取消、进度查看 |
| Ready | 浏览、选区、适用工具、保存、历史 |
| Editing / Saving | 浏览已提交版本、取消（依引擎能力）、强制终止；禁止再次修改 |
| EngineFaulted | 查看日志、强制关闭、重启、恢复 |
| Closing | 禁止新任务，保留强制关闭入口 |

模型状态是独立维度：NotConfigured/Validating/Invalid/Ready/Loading/Loaded/Running/Error；硬件监控状态也是独立维度，不应使编辑器状态组合爆炸。使用集中 EditorStateStore 与 CanExecute 规则。保存/历史/模型操作由应用服务再次校验，不仅依赖按钮置灰。对打开、编辑、保存使用单一会话写操作闸门，避免双击并发；取消和进程管理必须绕开写操作闸门。

图像状态至少包含 SessionId、Version（按真实协议类型）、SavedVersion/Dirty、Path、Width、Height、CanUndo、CanRedo；快照元数据来自引擎，撤销与重做状态由 GUI 历史计算。引擎重新启动生成新的连接 generation，丢弃旧连接迟到的任务和瓦片消息。保存失败保留 dirty；撤销到保存点按引擎报告更新；GUI 管理最多 15 步历史及重做分支，PIPE 管理工作区磁盘预算。

## 7. PIPE 通信与接口适配

### 7.1 接入前核对（开发第一个任务）

从已构建 PIPE.exe 的 `--help`、`--version`、实际源码或开发者提供的协议测试记录中核对以下内容：serve 启动参数、engine.ready 握手、命令及参数类型、响应与终态事件、任务取消、任务进程映射、瓦片坐标及文件引用寿命、缓存路径与清理、模型能力发现。使用小图完成一次 open → edit → undo → save-as → close → shutdown 的烟雾测试，再锁定适配器。保存实际协议样本至 tests/Fixtures/PipeProtocol；缺失能力记录为阻塞项，不能在 GUI 伪造。对已存在的兼容接口优先做映射，不改变 PIPE 核心。

### 7.2 启动与握手

基线启动命令（顺序、参数名须依实际 help 确认）：

```powershell
PIPE.exe serve --transport stdio --config "D:/ImageEdit-lite/config/pipe.json" --workspace "D:/ImageEdit-lite/data/sessions" --telemetry off --offline true --owner-pid 1234
```

由进程监督器使用绝对可执行文件路径、明确工作目录、正确转义的 argv、重定向三条标准流、局部环境变量启动；不通过 cmd.exe 拼接执行字符串。设置 Job Object 后恢复进程。等待 engine.ready，校验协议主版本，查询 engine.capabilities、backend.list、model.list、config.get、cache.info。确认实际运行数据路径位于应用根目录，不符合便携策略时停止托管运行并提示修复。启动超时建议 15 秒（可配置，不包括模型加载），失败保留诊断并允许重试。

### 7.3 请求与事件

每行 UTF-8 JSON；stdout 仅协议，stderr 独立持续排空并写入有限日志。请求 ID 唯一；taskId 关联长任务；sessionId 和 baseVersion 关联编辑版本。示例：

```json
{"protocolVersion":"1.1","requestId":"r1","command":"edit.run","sessionId":"s1","baseVersion":3,"parameters":{"operation":"sharpen","region":{"type":"rectangle","x":100,"y":200,"width":1024,"height":768},"parameters":{"amount":1.5,"radius":2.0}}}
```

```json
{"protocolVersion":"1.1","requestId":"r1","ok":true,"result":{"taskId":"t1"}}
{"protocolVersion":"1.1","event":"task.progress","requestId":"r1","taskId":"t1","sessionId":"s1","data":{"phase":"processing","message":"正在处理图像","progress":0.65,"elapsedMs":1230,"phaseElapsedMs":1100}}
{"protocolVersion":"1.1","event":"task.completed","requestId":"r1","taskId":"t1","sessionId":"s1","data":{"version":4,"dirty":true,"invalidatedRegion":{"type":"full"}}}
```

上例为协议示意，实际消息字段、任务时间戳与版本类型以真实实现为准。命令确认不等于任务完成；必须等待终态或查询真实状态。处理终态与确认乱序（先登记 requestId，再发送；按 requestId/taskId 缓存短期早到事件）。未知事件可记录，未知主版本拒绝。协议损坏时记录截断原文、进入故障处理，不无限重试写入。

### 7.4 功能接口映射

| GUI 功能 | 基线 PIPE 接口 |
|---|---|
| 握手与能力 | engine.ready / engine.info / engine.capabilities / engine.health |
| 文件与会话 | image.open / close / info / save / save_as |
| 预览与瓦片 | image.preview / image.tile |
| 传统工具 | edit.list / edit.describe / edit.run |
| AI 工具 | ai.list / ai.describe / ai.run |
| 模型管理 | model.list（check）、model.inspect_file（configure）、model.config、model.add、model.update、model.remove、ai.list |
| 历史 | image.retain 选择检查点和保留集，历史由 GUI 管理 |
| 任务 | task.status / cancel / terminate；task.started / phase / progress / log / completed / failed / cancelled |
| 进程与恢复 | engine.processes / session.list / session.recover / engine.shutdown |
| 资源警告 | resource.warning |
| 缓存 | cache.info / cache.clean / cache.cleaned |
| 模型指标 | model.status / model.metrics |
| 硬件 | hardware.info / telemetry.configure / hardware.metrics |
| 配置 | config.get / config.set |
| 图像变化 | 编辑任务返回候选快照，`image.retain` 确认后由 GUI 刷新 |

表中斜杠省略共同前缀，如 `image.save_as`。CLI 子命令命名可能不同，禁止把常驻协议名称直接当作 CLI 参数。没有实际支持的操作不显示为可用。

### 7.5 C# 通信结构

```csharp
// Core 中的应用接口；字段以真实 PIPE 协议调整。
public interface IPipeClient : IAsyncDisposable
{
    Task<PipeResponse> SendAsync(PipeRequest request, CancellationToken ct);
    IAsyncEnumerable<PipeEvent> ReadEventsAsync(CancellationToken ct);
}

public interface IProcessSupervisor : IAsyncDisposable
{
    Task StartAsync(CancellationToken ct);
    Task StopAsync(CancellationToken ct);
    Task ForceStopTreeAsync(CancellationToken ct);
}
```

Infrastructure 内部以 Channel 或 SemaphoreSlim 串行写 stdin；一个持续读取 stdout 的后台循环解析并分派响应与事件；ConcurrentDictionary 维护 requestId 对应的 TaskCompletionSource（RunContinuationsAsynchronously）。事件由单个应用层消费者分发。终态、版本和错误事件可靠保留；高频遥测仅保留最新样本，瓦片请求有界并优先当前视口。stderr 单独读取避免管道阻塞。限制单条消息长度、待处理请求数和日志条数；协议上限按实际 schemas 设置。连接关闭立即完成所有未决请求为中断错误。

区分四类时间限制：握手、单次确认、任务执行、正常退出。长任务不使用固定 HTTP 式短超时；请求等待取消不等于终止引擎任务，必须显式发送 task.cancel 或 task.terminate。心跳独立于 UI 与任务等待，仅在引擎已有对应接口时使用；默认建议 2 秒间隔、15 秒失联告警。不要自行添加未经支持的 heartbeat 命令。引擎主动监测 EOF/所有者句柄的逻辑仍应验证。

## 8. WPF 大图渲染实现

### 8.1 渲染组件

`ImageViewport : FrameworkElement` 维护 VisualCollection，其中 TileLayer 使用 DrawingVisual 绘制瓦片，OverlayLayer 绘制选区及顶点。实现 VisualChildrenCount/GetVisualChild，剪裁至视口；无需为每个瓦片创建复杂控件。画布模型只保存原图宽高、变换、瓦片引用和选区；不要创建原图尺寸的 WPF Bitmap。小图可视为单层/少量瓦片，不另建编辑体系。

图像瓦片由 PIPE 返回文件路径、层级、坐标、实际尺寸、版本。后台使用 BitmapImage 或 BitmapDecoder 解码，使用 BitmapCacheOption.OnLoad 或等效方式释放文件流，Freeze 后再跨线程交给 Dispatcher。预览优先于高分辨率瓦片，避免白屏。渲染用 8-bit 代理不改变源图位深；明确区分显示色彩转换与保存结果。

### 8.2 视口变换

原图像素坐标 `(x,y)` 映射到 WPF DIP：

```text
viewX = x * scaleX + translateX
viewY = y * scaleY + translateY
imageX = (viewX - translateX) / scaleX
imageY = (viewY - translateY) / scaleY
```

scaleX/Y 包含缩放和 DPI 换算；通过 `VisualTreeHelper.GetDpi` 获取 DPI。100% 定义为设备像素映射，避免高 DPI 下将 DIP 与设备像素混淆。以鼠标或视口中心为锚点缩放：先反算锚点原图坐标，再更新比例和平移，使锚点不漂移。方向键以视口 DIP 步长移动；长按可连续平移。窗口尺寸/DPI 改变时重新计算显示比例或保持中心。

### 8.3 瓦片调度与缓存

设金字塔 level L 下采样因子为 `2^L`（仅当实际 PIPE 使用此定义），选择最接近当前设备像素比例的层级；向低分辨率回退以避免过度请求。把视口逆变换到原图，求与图像交集，再依据层级和 tileSize 计算瓦片索引。边缘瓦片使用实际尺寸。每个键至少包含 connectionGeneration、sessionId、imageVersion、level、tileX、tileY。

- 拖拽和缩放期间立即变换已有瓦片；视口请求建议节流 50–100ms，后台有限并发（初始 2–4 个，实测调整）。
- 缓存按解码字节数执行 LRU，默认 GUI 128 MiB；不无限缓存全部金字塔；可见块优先保留。原生解码及 WPF 内部纹理仍需实测，不把该预算视为进程硬上限。
- 过期请求结果不用于当前视口；必要时保留在同版本 LRU。引擎版本改变时禁止显示旧版本作为新图；加载中可明确标注上一版本占位。若 PIPE 提供可靠跨版本复用契约，仅复用未受影响瓦片，否则按版本整体失效。
- 瓦片文件读取需遵循 PIPE 的引用寿命约定；若没有引用释放协议，先验证文件在响应后可稳定打开并及时完整解码，避免清理竞态。GUI 不修改或删除 PIPE 内部瓦片文件。
- 60 FPS 为缓存命中下交互目标，不是已验证指标。记录 UI 帧时间、瓦片 P95 延迟、打开首张预览耗时、峰值内存和磁盘占用。

## 9. 进程生命周期与资源安全（P0）

### 9.1 Job Object 实现

GUI 主进程拥有独立 Job，每次启动引擎创建新的 Job。Win32 操作放到 Infrastructure/Processes，使用 SafeHandle 管理原生句柄。

```text
CreateJobObjectW（不可继承句柄）
→ SetInformationJobObject（KILL_ON_JOB_CLOSE）
→ 创建 stdin/stdout/stderr 匿名管道
→ CreateProcessW（CREATE_SUSPENDED，显式可继承句柄列表）
→ AssignProcessToJobObject
→ 关闭父进程不需要的管道端
→ ResumeThread
→ 启动异步通信、等待 engine.ready
```

使用 STARTUPINFOEX + PROC_THREAD_ATTRIBUTE_HANDLE_LIST 限制子进程继承范围；Job 句柄不得被子进程继承。禁止 breakaway，所有后代留在 Job；不能在普通 Process.Start 之后才加入 Job（存在派生逃逸窗口）。若 Job 创建、分配或恢复失败，终止尚未运行的进程，关闭所有句柄，显示错误；不降级为无约束运行。若调用方本身受其他 Job 约束，验证嵌套 Job 兼容性，失败安全退出。外部已运行的推理服务不纳入首版托管模式。

GUI 正常退出或被强杀时最后一个 Job 句柄关闭，操作系统负责终止成员。PIPE 自身异常退出但 GUI 尚存时，监督器也必须关闭/终止整个旧 Job，不能只等待 PIPE 主 PID；随后才能启动新的引擎实例。独立 CLI 与其他 GUI 实例不受影响。GPU 驱动挂起可能延迟资源释放，界面报告实际状态。

### 9.2 用户控制与任务管理

| 操作 | 实现 |
|---|---|
| 取消任务 | task.cancel，允许协作清理及事务回滚 |
| 强制终止任务 | task.terminate，由 PIPE 终止目标 worker 子树；不要求等待取消超时 |
| 强制关闭引擎 | GUI 直接 TerminateJobObject 或关闭持有的 Job；不依赖 JSONL |
| 重启引擎 | 确认旧 Job 已退出，重新握手并恢复会话 |

取消宽限建议 5 秒；正常关闭宽限 10 秒。用户可提前选择强制结束。若 task.terminate 无响应或实际引擎不支持按任务隔离终止，明确告知只能关闭整个本实例引擎，再由 GUI 执行 Job 终止。禁止按进程名称或未经校验 PID 批量杀进程。若实现独立 worker 直控，必须有真实进程句柄/创建时间与 Job 成员身份及专属子树映射，不能只信任 PID；首版不另建这一套控制机制，优先复用 PIPE。任务页显示任务、阶段、用时、角色、PID、可测资源；遥测关闭仍提供终止入口。

### 9.3 正常关闭流程

```mermaid
flowchart TD
    A[请求关闭窗口] --> B{任务运行中?}
    B -->|是| C[等待 / 取消 / 强制停止 / 返回]
    B -->|否| D{未保存?}
    C --> D
    D -->|是| E[保存 / 放弃 / 返回]
    D -->|否| F[停止接单并释放 GUI 瓦片引用]
    E --> F
    F --> G[engine.shutdown 并异步等待]
    G --> H{超时或失联?}
    H -->|是| I[确认后终止 Job]
    H -->|否| J[确认进程树退出]
    I --> J
    J --> K[清理本实例 GUI 缓存 / 刷新日志 / 释放句柄]
    K --> L[关闭窗口]
```

WPF Closing 事件先取消本次关闭，异步完成协调后设置 allowClose 并再次关闭，避免 UI 线程同步 WaitForExit 或关闭事件重入。返回操作在相应对话框阶段中止流程；保存失败不可继续默认为放弃。正常关闭前 PIPE 自行清理工作文件，GUI 自行清理显示缓存。强杀不能保证 finally/退出回调执行，因此启动恢复不可省略。

## 10. 便携式发行与目录管理（P0）

### 10.1 最终发行结构

```text
ImageEdit-lite/
├── ImageEdit-lite.exe
├── *.dll / *.deps.json / *.runtimeconfig.json   # .NET 自包含输出
├── [WPF/.NET 原生运行时文件及必要子目录]         # 保留 publish 真实布局
├── engine/
│   ├── PIPE.exe
│   ├── _internal/
│   ├── native/
│   └── backends/
├── models/
│   ├── gguf/
│   ├── onnx/
│   ├── encoders/
│   └── manifests/
├── config/
│   ├── app.json
│   └── pipe.json
├── data/
│   ├── cache/
│   │   ├── gui/
│   │   ├── pipe/
│   │   └── runtime/
│   ├── temp/
│   ├── sessions/
│   ├── recovery/
│   └── logs/
├── licenses/
└── README.txt
```

.NET 文件夹式自包含发布默认在 EXE 同级放置运行时文件，不擅自挪到 runtime/ 造成启动失败；若未来希望目录更整洁，可用原生启动器调用子目录中的 WPF 发布文件，但首版无需多一个启动进程。PIPE 及 Python 依赖按实际 onedir 结构原样放入 engine/。

### 10.2 路径管理

AppPaths 以 `AppContext.BaseDirectory` 作为根，不依赖当前工作目录。所有软件自管内部路径从根解析；持久化相对路径，运行时转换为绝对路径再交给 PIPE，避免两端相对路径基准不同。启动前检查根目录可写、数据目录可创建、磁盘安全余量、引擎存在、路径合法；失败明确提示移至可写目录，不静默回退 AppData。安装目录不推荐 Program Files/Windows；网络盘或移动盘的行为须单独测试。

```csharp
public sealed class AppPaths
{
    public string Root { get; } = Path.GetFullPath(AppContext.BaseDirectory);
    public string EngineExe => Path.Combine(Root, "engine", "PIPE.exe");
    public string Models => Path.Combine(Root, "models");
    public string Config => Path.Combine(Root, "config");
    public string Data => Path.Combine(Root, "data");
    public string Cache => Path.Combine(Data, "cache");
    public string Temp => Path.Combine(Data, "temp");
    public string Sessions => Path.Combine(Data, "sessions");
    public string Recovery => Path.Combine(Data, "recovery");
    public string Logs => Path.Combine(Data, "logs");
}
```

用户主动选择的外部源图、输出图或模型可存绝对路径，标识为外部资源，禁止清理器触碰。GUI 生成的内部清单位于 models/.registered。应用目录内的组件以清单目录为相对基准，外部组件保存绝对路径。PIPE 的 SQLite 注册表保存相对于工作区的清单路径。升级和迁移时一并保留 config、models 和 data/sessions 中的模型注册表。迁移软件目录前关闭所有进程；活动会话不支持跨目录移动。若配置中外部模型失效，提示重新选择。

### 10.3 第三方缓存与环境变量

GUI 在任何会使用临时目录的自管组件初始化前设置进程级临时路径；启动 PIPE 时明确传递其环境块，确保后代继承。只更改本进程及其子进程，不修改系统全局变量。

| 环境变量 | 目标路径（相对于 Root） |
|---|---|
| TEMP / TMP / TMPDIR | data/temp（可按实例隔离） |
| HF_HOME | data/cache/runtime/huggingface |
| HF_HUB_CACHE | data/cache/runtime/huggingface/hub |
| TORCH_HOME | data/cache/runtime/torch |
| CUDA_CACHE_PATH | data/cache/runtime/cuda |
| XDG_CACHE_HOME | data/cache/runtime/xdg |
| PYTHONPYCACHEPREFIX | data/cache/runtime/python |
| HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE | 1 |

按实际后端版本核查其他专用缓存，如 Triton、TorchInductor、模型下载缓存、原生库配置。不能仅设上述变量就宣称所有库已重定向；冻结环境后逐个后端测试。PIPE 自身配置、工作目录、日志、恢复数据必须显式指定；如果当前实现仍硬编码 LOCALAPPDATA，需对 PIPE 做最小路径配置补丁并回归测试。这是绿色发行的阻塞项，而非 GUI 可单独解决的问题。避免使用 PyInstaller onefile 或其他默认向系统临时目录自解压的发行方式。离线变量只约束支持它们的库，不是 OS 网络沙箱；不允许自动模型下载或远程代码执行。

### 10.4 配置示例

`config/app.json`（GUI 持久化；PIPE 参数由适配器映射，不直接假设其 schema）：

```json
{
  "schemaVersion": 1,
  "deployment": {"mode": "portable", "offline": true},
  "engine": {"executable": "engine/PIPE.exe", "config": "config/pipe.json", "startupTimeoutMs": 15000, "cancelGraceMs": 5000, "shutdownGraceMs": 10000},
  "storage": {"dataRoot": "data", "modelsRoot": "models", "cleanupOnExit": true, "reclaimOrphansOnStartup": true, "minimumFreeMiB": 5120},
  "view": {"tileCacheMiB": 128, "maxTileRequests": 4, "requestDebounceMs": 80},
  "monitor": {"mode": "off", "intervalMs": 1000, "showHardware": false, "showModel": true},
  "logging": {"maxMiB": 50, "retentionDays": 7},
  "ui": {"language": "zh-CN", "theme": "light"}
}
```

`config/pipe.json` 沿用实际 PIPE schema；GUI 默认 15 步历史，引擎默认 20 GiB 工作数据预算、256 MiB 引擎图像缓存、单 AI 任务。上述容量是初始建议，非性能实测。预算不足明确拒绝或经确认降低可保留历史，不无声删活动数据。应用配置保存使用同目录临时文件+原子替换，保留最近一份有效配置（计入目录），损坏时提示恢复；不向 Registry 保存软件配置。多实例共享配置时使用短时文件锁与原子写入，运行状态配置按实例隔离，避免覆盖未读更新。

### 10.5 发布、升级、卸载

```powershell
dotnet publish src/ImageEditLite.App/ImageEditLite.App.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=false -p:PublishTrimmed=false -o artifacts/publish/win-x64
```

使用发布脚本复制 PIPE 完整目录、配置模板、依赖许可证与可选模型，执行烟雾测试后打包 ZIP；不在用户首次运行时安装 Python/.NET 或自动下载模型。目标机仍需要兼容的 Windows 与 GPU 驱动；检查 VC++/原生 DLL 等可再发行依赖，按许可随包 app-local 发行或明确前置条件。不能承诺所有硬件无驱动也能运行 AI。

建议 Basic（传统功能）、AI Ready（带推理后端，用户添加本地模型）、Full（带已获再发行许可的模型及运行时）为同代码不同包；默认模型预设不等于捆绑权重。Full 模型体积很大，应支持离线组件增量包。升级时关闭软件，替换程序和引擎运行文件，保留 config/models，必要时迁移配置；不保留无用旧依赖。卸载：退出确认进程树结束后删除整个应用目录；事先提示未保存恢复、配置和目录内用户主动保存的图像也会删除。外部源图、外部输出及外部模型不删除。

Windows 自身可能产生 Prefetch、错误报告、最近访问记录、GPU 驱动缓存等系统级痕迹；不承诺法证意义零痕迹。应用不主动在根目录外持久化自管数据，使用 ProcMon 对完整进程树验证。系统文件对话框产生的系统历史与用户指定输出文件是明确边界。

## 11. 缓存与恢复管理（P0）

| 数据类别 | 所属 | 生命周期 |
|---|---|---|
| GUI 显示缓存 | GUI | 无引用时按 LRU/会话结束清理 |
| PIPE 瓦片/金字塔/索引 | PIPE | 版本失效、会话结束、预算回收 |
| ROI/Mask/推理中间结果 | PIPE | 任务结束/失败/取消后释放 |
| 工作像素及快照索引 | PIPE | 活跃版本引用保护；关闭或 GUI 释放引用后回收 |
| 异常恢复 | 各自负责 | 最小必要数据；恢复或用户确认放弃后清除 |
| 运行时编译缓存 | 后端 | 空闲且无锁时清理，可能影响下次启动速度 |
| 日志 | GUI / PIPE | 轮转及过期删除；建议 50 MiB/7 天 |
| 模型与配置 | 用户 | 不属于缓存，默认永久保留 |

「资源与缓存」解析 `cache.info` 和 `cache.clean`。主窗口显示工作区、磁盘余量、当前实例占用、分类占用和待恢复图像数。清理先估算，执行后显示实际释放量、跳过量、耗时及失败路径和原因。容量统一用可读单位显示。删除恢复数据仍需单独确认。

每个实例分配 UUID，记录所有者 PID、创建时间、独占锁和实例目录；每会话、任务有独立子目录。异常重启时先获取实例锁、确认旧进程身份失效，再删除孤立数据；不能仅按 PID 或目录时间判断。若会话存在未保存结果，先识别恢复数据并提示恢复/放弃。清理须限制在应用自管白名单目录，拒绝路径穿越、符号链接、junction/reparse point，不递归删除无法验证归属的目录。对路径校验和文件删除竞态采用受控目录、锁和重新验证；清理失败记录并下次重试。多实例共享运行时缓存需有锁，禁止一方退出清除另一方正在使用的数据。

## 12. 工程文件结构说明

建议保持三个生产项目，避免小型软件拆分过度；Presentation 位于 App 内，Core 不依赖 WPF，Infrastructure 不依赖 App。

```text
ImageEdit-lite/
├── ImageEditLite.sln
├── Directory.Build.props              # Nullable、版本、编译规则
├── Directory.Packages.props           # 可选：集中 NuGet 版本
├── global.json                        # 锁定 .NET SDK
├── README.md
├── docs/
│   ├── ImageEdit-lite_功能与技术设计.md
│   ├── PIPE_技术设计.md
│   └── pipe-contract-notes.md         # 实际接口差异与兼容矩阵
├── src/
│   ├── ImageEditLite.App/
│   │   ├── ImageEditLite.App.csproj   # net10.0-windows / UseWPF / WinExe
│   │   ├── App.xaml / App.xaml.cs     # 启动、组合根、异常与退出
│   │   ├── Views/
│   │   │   ├── MainWindow.xaml
│   │   │   ├── SettingsWindow.xaml
│   │   │   ├── TaskManagerWindow.xaml
│   │   │   ├── ImageInfoWindow.xaml
│   │   │   └── Panels/
│   │   │       ├── ToolbarView.xaml
│   │   │       ├── SelectionToolsView.xaml
│   │   │       ├── TraditionalToolsView.xaml
│   │   │       ├── AiToolsView.xaml
│   │   │       ├── TaskProgressView.xaml
│   │   │       ├── ModelMonitorView.xaml
│   │   │       ├── HardwareMonitorView.xaml
│   │   │       └── CacheSettingsView.xaml
│   │   ├── ViewModels/
│   │   │   ├── MainWindowViewModel.cs
│   │   │   ├── EditorViewModel.cs
│   │   │   ├── ToolPanelViewModel.cs
│   │   │   ├── SettingsViewModel.cs
│   │   │   ├── TaskMonitorViewModel.cs
│   │   │   ├── ModelMonitorViewModel.cs
│   │   │   └── HardwareMonitorViewModel.cs
│   │   ├── Controls/
│   │   │   └── ImageViewport.cs       # DrawingVisual、鼠标键盘、DPI
│   │   ├── Rendering/
│   │   │   ├── TileRenderer.cs
│   │   │   ├── TileRequestScheduler.cs
│   │   │   ├── BitmapTileCache.cs
│   │   │   └── SelectionOverlay.cs
│   │   ├── Services/                  # WPF 实现的对话框/Dispatcher 接口
│   │   └── Resources/                 # 颜色、样式、图标、字符串
│   ├── ImageEditLite.Core/
│   │   ├── ImageEditLite.Core.csproj # net10.0，不引用 WPF
│   │   ├── Models/                    # ImageSession、EditRegion、TileKey、TaskState
│   │   ├── Contracts/                 # IPipeClient、IProcessSupervisor 等
│   │   ├── State/EditorStateStore.cs
│   │   ├── Services/
│   │   │   ├── EditorService.cs      # 打开/保存/会话协调
│   │   │   ├── EditService.cs        # 传统与 AI 请求编排
│   │   │   ├── ModelService.cs       # 能力、默认模型、状态
│   │   │   ├── TaskService.cs        # 任务事件、取消、终态
│   │   │   ├── HistoryService.cs     # 管理 GUI 快照历史，不保存像素
│   │   │   └── ShutdownCoordinator.cs
│   │   └── Geometry/                  # 坐标、选区、瓦片范围纯逻辑
│   └── ImageEditLite.Infrastructure/
│       ├── ImageEditLite.Infrastructure.csproj
│       ├── Pipe/
│       │   ├── PipeClient.cs
│       │   ├── PipeProtocolAdapter.cs
│       │   ├── JsonLineTransport.cs
│       │   ├── PipeEventRouter.cs
│       │   └── Dtos/
│       ├── Processes/
│       │   ├── PipeProcessSupervisor.cs
│       │   ├── WindowsJobObject.cs
│       │   ├── NativeProcessLauncher.cs
│       │   └── NativeMethods.cs
│       ├── Storage/
│       │   ├── AppPaths.cs
│       │   ├── PortableEnvironment.cs
│       │   ├── SettingsStore.cs
│       │   ├── GuiCacheManager.cs
│       │   └── InstanceRecovery.cs
│       └── Logging/                   # 有界滚动日志
├── tests/
│   ├── ImageEditLite.Core.Tests/
│   ├── ImageEditLite.IntegrationTests/
│   ├── FakePipe/                      # 模拟协议、死循环、崩溃、子进程
│   └── Fixtures/PipeProtocol/
├── distribution/
│   ├── config/                        # 默认配置模板
│   └── README.txt
├── scripts/
│   ├── build.ps1
│   ├── stage-engine.ps1               # 引入已构建 PIPE，不重编算法
│   ├── publish.ps1
│   └── smoke-test.ps1
└── artifacts/                         # Git 忽略，发布输出
```

项目与命名空间使用 `ImageEditLite`，发行 EXE 和产品显示名采用 `ImageEdit-lite`。App 引用 Core 与 Infrastructure，Infrastructure 引用 Core；渲染、对话框在 App，避免 Core 依赖 Dispatcher/BitmapSource。可合并体量很小的文件，目录是职责规范而非要求每个文件必须独立。开发仓库不提交模型权重、缓存、运行时产物和用户图像；若 PIPE 为独立仓库，通过版本锁定的构建产物交付，禁止复制后修改其源码形成不可维护分支。

## 13. 实施顺序

| 阶段 | 交付与完成门槛 |
|---|---|
| P0-0 接口核对 | 真正运行 PIPE，锁定命令、能力、路径、终态；发现便携和进程控制缺失先修复 |
| P0-1 基础设施 | AppPaths、配置、Job Object、JSONL、模拟引擎；强杀 GUI 无残留受控 worker |
| P0-2 文件与渲染 | 打开/保存、标题、瓦片、缩放平移、键盘，完成大图样本测试 |
| P0-3 编辑 | 矩形/多边形、六项传统工具、历史与保存点 |
| P0-4 AI 与监控 | 模型管理、能力门控、三个快速工具、自定义指令、真实指标 |
| P0-5 资源管理 | 取消/终止/重启、缓存统计、自动清理、恢复与磁盘不足处理 |
| P0-6 发行 | 自包含 ZIP、无预装运行时环境测试、离线与迁移验证、外部写入审计 |
| P1 | 提交前 AI 候选预览、扩展算法、主题、批处理等 |

P0-1 起即建立进程安全与便携路径，不能拖到最后才集成。开发期间用 FakePipe 覆盖协议状态和 UI 行为，不需要每次加载真实 AI 权重。每阶段需单元测试、集成测试与可操作演示，不以界面截图代替功能验收。

## 14. 验收测试清单

以下验收继承旧功能规范 T01–T25，并增加便携发行及 WPF 专项测试。数值目标须在记录硬件、文件类型、解码尺寸后确定。

| ID | 场景 | 通过条件 |
|---|---|---|
| T01 | 约 200 MB TIFF/PNG，不同压缩/位深 | 有进度、首张预览、正常浏览保存，无崩溃 |
| T02 | 大图鼠标及键盘平移缩放 | 流畅、比例正确、不产生历史 |
| T03 | 默认全图锐化 | 无选框，提交 full，形成一次历史 |
| T04 | 矩形/多边形局部处理 | 坐标正确，无损输出选区外像素差异为 0 |
| T05 | 15 次编辑、撤销重做 | 空间充足时准确恢复；AI 重做不推理 |
| T06 | 保存、撤销至保存点 | 标题路径与 * 准确 |
| T07 | 模型未配置或无效 | 对应 AI 禁用，传统正常 |
| T08 | GGUF / ONNX 切换 | 按实际能力启用，不要求重启 GUI |
| T09 | 自定义 AI 指令 | 有真实进度、正确映射、可撤销 |
| T10 | 通过自定义指令编辑背景 | 局部合成遵守选区 |
| T11 | 扩散模型运行 | Steps 与耗时真实，Token 不适用显示 N/A |
| T12 | 开启/隐藏/关闭硬件监控 | 隐藏不影响任务；关闭停止周期传输 |
| T13 | OOM、worker 崩溃、取消 | 未提交结果不损坏原图及旧版本 |
| T14 | 磁盘满/保存失败 | 错误明确、保留 dirty 和原文件 |
| T15 | 完全离线运行 | 已交付组件正常工作，不自动下载 |
| T16 | 文本框输入 +/-、方向键 | 不触发画布快捷键 |
| T17 | AI 分辨率超限 | 不经同意不降采样 |
| T18 | 独立 PIPE CLI | GUI 无专属算法依赖，协议可供其他客户端复用 |
| T19 | CPU/AI 运行时强杀 GUI | 本实例所有受控进程停止 |
| T20 | 模拟不响应取消的任务 | GUI 可终止，旧版本保留 |
| T21 | PIPE 完全失联 | GUI 可直接终止 Job 并重启 |
| T22 | 正常关闭窗口 | 无孤儿进程，主动清除无引用缓存 |
| T23 | 异常退出后启动 | 回收孤立缓存，保护恢复数据 |
| T24 | 手动清理 | 实际路径、预计及实际释放量准确，保护模型和活动数据 |
| T25 | 两实例同时运行 | 终止/清理一方不影响另一方 |
| T26 | 新 Windows 测试环境解压 | 无预装 .NET/Python 时传统功能可运行 |
| T27 | 移动目录，含中文、空格、长路径 | 相对配置可迁移；不支持的长路径明确提示 |
| T28 | 根目录不可写 | 明确报错，不回退 AppData |
| T29 | ProcMon 文件写入审计 | 应用自管数据在根目录；外部写入逐项解释并消除非授权项 |
| T30 | 关闭后删除应用目录 | 无自管目录外遗留、系统服务或注册表安装项 |
| T31 | DPI 100%/150%/200%、跨屏 | 100% 定义正确，选区映射准确 |
| T32 | 快速缩放、换图、版本变化 | 过期瓦片不覆盖当前版本，内存有界 |
| T33 | JSONL 断行/乱序/大量 stderr/遥测 | 不死锁；终态可靠；未知协议明确故障 |
| T34 | Job 创建/分配失败 | 拒绝启动，不留下无约束引擎 |
| T35 | PIPE 主进程先崩溃、worker 存活 | GUI 终止旧 Job，重启不遗留资源 |
| T36 | 缓存中 junction/符号链接 | 不越界删除外部文件 |
| T37 | 多页 TIFF、透明图另存 JPEG | 不静默丢页或 Alpha；有明确提示 |
| T38 | 关闭时保存失败、取消与提交竞争 | 不误报退出成功/回滚，保持真实状态 |
| T39 | 后端缓存重定向、模型注销 | 不写默认 C 盘缓存；注销不删权重 |
| T40 | 配置损坏、升级与恢复 | 明确错误或恢复有效配置，模型及用户文件保留 |

性能记录至少包含：首张预览与完整导入耗时、视口帧时间/瓦片 P95 延迟、GUI 与 PIPE 峰值 RSS、VRAM 峰值、历史磁盘增长、取消/终止延迟、缓存清理耗时。200 MB 是文件级测试入口而非解码内存上限；建议测试 8-bit/16-bit、RGB/RGBA/灰度及不同压缩 TIFF。以普通 CPU-only 设备及两档 GPU 设备验证传统功能和不同模型能力，不承诺任意 GPU 支持任意模型。

## 15. 开发约束与待确认事项

1. 已确认：产品名 ImageEdit-lite；Windows WPF/C#；独立 PIPE；便携式目录；用户资源控制；最新功能规范。
2. 建议选型：.NET 10 LTS、CommunityToolkit.Mvvm、DrawingVisual、三项目结构、自包含 ZIP、初始缓存及时间预算。依赖版本需在真实构建环境锁定，发布兼容性需验证。
3. 待确认：PIPE 实际命令、协议 schema、默认路径配置、模型组件、瓦片文件生命周期、任务终止能力及恢复机制。不可假设 Codex 实现与设计文档完全一致。
4. 需要验证：Job Object 嵌套及派生进程、第三方库缓存重定向、后端再发行许可、GPU 驱动兼容、真实大图性能和 AI 局部编辑质量。
5. 明确取舍：首版单窗口单图、直接提交后可撤销、无复杂图层、无自定义通用参数表单引擎；不为首版重写 PIPE。若基础接口缺失，优先最小兼容修订并记录实际接口差异。
6. 不允许为了“绿色”而清理系统级文件、其他应用数据或用户原图；删除目录即卸载指软件自有数据与程序，非操作系统零痕迹保证。

**最终架构原则：ImageEdit-lite 是交互外壳，PIPE 是独立计算资产；二者通过明确协议协作，所有应用资源都应可定位、可监测、可控制、可释放。**
