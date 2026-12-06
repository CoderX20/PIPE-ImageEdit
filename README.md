# PIPE 图像编辑套件

本工作区是一个**在 Windows x64 上完全本地、离线运行的图像编辑产品集合**，由两个可独立使用、也可组合运行的部分组成：

| 组成 | 版本 | 形态 | 职责 |
| --- | --- | --- | --- |
| **PIPE**（Python Image Process Engine） | V0.3.3 | CLI + 常驻 JSONL 服务 + Windows Forms 参考界面 | 图像读写、传统算法、局部 AI 推理、会话/版本/历史、恢复、硬件遥测 |
| **ImageEdit-lite** | V1.1.3 | WPF 桌面应用（.NET 10） | 面向普通用户的单窗口编辑器，负责界面、选区、交互与进程托管 |

两者职责严格分离：**像素计算全部在 PIPE**，ImageEdit-lite 只做展示、交互、命令组织与客户端资源控制，通过 STDIO + UTF-8 JSONL（协议版本 1.1）通信。ImageEdit-lite 发行包内自带 PIPE V0.3.3 与 FLUX.2 Klein 4B 模型，解压即用。

## 核心能力

- **传统编辑**：锐化、对比度、基础 RGB 增益、四种色彩匹配、去噪、裁剪和马赛克。局部无损编辑保留选区外像素，色彩匹配按用户选择使用外围或有效的 AI 上下文。
- **局部 AI 编辑**：FLUX.2 Klein 4B 本地推理（GGUF + Vulkan），支持修复、去水印、去物体、换背景、抠图及自然语言自定义指令；三通道推理、原坐标回填，灰度/16 位图像同样适用。
- **三个独立控制项**：保真提示词注入（`preserveOriginalStyle`）、ECC 配准（`composition.alignment`）、边缘羽化（`composition.enableFeather`），互不隐式联动。
- **大图处理**：约 200 MB 扫描件，磁盘分块存储、金字塔瓦片、预览文件交接，不在 GUI 中解码整图。
- **事务与恢复**：写时复制、15 步历史、SQLite 快照索引、异常退出后的恢复检查点与缓存回收。
- **可观测性**：任务阶段事件、进度、耗时、模型指标、CPU/内存/GPU/磁盘采样。
- **离线与便携**：不注册服务、不要求管理员权限、不写注册表、不自动联网下载；ZIP 解压即用，运行时/引擎/模型/缓存集中在应用目录。

## 根目录结构

```text
E:\DSH\PIPE\
├─ PIPE\                      PIPE 引擎工程（Python，V0.3.3）
├─ ImageEdit-lite\            WPF 桌面编辑器工程（C#，V1.1.3）
├─ models\                    共享 AI 模型（默认 FLUX.2 Klein 4B 全套权重）
├─ releases\                  对外发布的产品压缩包（仅保留最新版本）
├─ verify-v03\                V0.3 验收产物（flux-final、pytest-final）
├─ AGENTS.md                  工作区开发约定
├─ 小型图像处理软件_功能设计.md      产品级功能规格 v1.1（原始需求）
├─ PIPE_技术设计.md            PIPE 技术设计原稿 v1.1
├─ ImageEdit-lite_功能与技术设计.md  ImageEdit-lite 设计原稿 V1.0
└─ PIPE_ImageEdit-lite_第三版修改意见.md  第三轮需求变更（R01–R04）
```

设计文档分两套：**根目录的版本是需求/设计原稿**，**子工程内的版本是对齐当前实现的更新稿**（`PIPE/PIPE_技术设计.md` 为 V0.3.3 实现版，`ImageEdit-lite/docs/ImageEdit-lite_功能与技术设计.md` 为 V1.1.3 版）。两套并存，修改实现时以子工程内的文档为准。

## PIPE 引擎（V0.3.3）

Python 3.11–3.12，入口 `PIPE/pipe_main.py`（由 `pipe_engine.cli.parser.main` 构造命令）。发行版为 PyInstaller onedir 的 `PIPE.exe` + `PIPE-GUI.exe`。

### 命令组

| 命令组 | 主要子命令 |
| --- | --- |
| `engine` | `info`、`health`、`capabilities` |
| `image` | `info`、`convert`、`preview`、`tile` |
| `edit` | `list`、`describe`、`run` |
| `ai` | `list`、`describe`、`run` |
| `backend` | `list`、`info`、`validate` |
| `model` | `list`、`info`、`validate`、`add`、`remove` |
| `hardware` | `info`、`monitor` |
| `cache` | `info`、`clean` |
| `serve` | 常驻 JSONL 服务（stdio） |
| `gui` | 启动参考界面 |

### 模块划分（`PIPE/pipe_engine/`）

| 模块 | 职责 |
| --- | --- |
| `cli` | argparse、单次命令、STDIO 服务 |
| `protocol` | 请求校验、响应、事件、UTF-8 编解码 |
| `core` | 任务、会话、工作进程、预算与恢复 |
| `imaging` | IO、分块、预览、坐标、合成、快照存储 |
| `algorithms` | 传统工具注册与参数描述 |
| `inference` | 模型注册、能力检查、后端适配（GGUF / ONNX） |
| `history` | 版本索引、撤销重做、事务 |
| `telemetry` | 硬件采样与事件时序 |

### 构建与运行

```powershell
# 构建 Windows x64 发行目录（默认 dist/PIPE，发布版用版本化目录）
& .\build\build-windows.ps1
& .\build\build-windows.ps1 -DistPath .\dist\0.3.3

# 源码方式运行
& .\.venv\Scripts\python.exe .\pipe_main.py --version

# 开发测试
& .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/integration
```

详细参数、命令示例与协议说明见 [`PIPE/README.md`](PIPE/README.md)、[`PIPE/docs/README.md`](PIPE/docs/README.md)、[`PIPE/build/README.md`](PIPE/build/README.md)。

## ImageEdit-lite 桌面端（V1.1.3）

.NET 10（`global.json` 固定 SDK 10.0.404）+ WPF + 轻量 MVVM，自包含 win-x64 发布。

- **界面**：单窗口、单图像、无图层；左侧选区（浏览/矩形/多边形/清除），中间瓦片视口，右侧传统工具与 AI 工具面板，底部任务进度、日志、模型与硬件监控，状态栏显示尺寸/位深/DPI/缩放/模型与引擎状态。
- **传统工具树**：按分类展开，支持中文、英文和关键词搜索。参数草稿按工具保留，由用户点击「应用编辑」提交。
- **AI 面板**：本地外扩（像素或百分比，默认 16 px）、保真提示词、ECC、羽化可分别开关；背景编辑走「自定义指令」；可重试的配准失败自动重试一次，仍失败则保留上一版本。
- **模型管理**：随包 FLUX.2 Klein 4B，可在表格中添加、编辑和注销本地 GGUF、Safetensors 或 ONNX 模型，支持配置配套组件与兼容 LoRA。
- **资源与缓存**：按类别展示缓存容量、磁盘余量与可清理空间，清理后报告实际释放量、跳过项、耗时与失败项。
- **进程安全**：以 Win32 Job Object（`KILL_ON_JOB_CLOSE`）托管 PIPE，挂起启动、身份校验、心跳、强制终止。

### 工程结构

```text
ImageEdit-lite\
├─ src\ImageEditLite.App            WPF 界面、视口、视图模型、应用服务
├─ src\ImageEditLite.Core           图像会话、选区校验、领域契约与状态
├─ src\ImageEditLite.Infrastructure JSONL 协议、Job Object 托管、便携目录、日志
├─ tests\                           Core 单元测试、集成测试、FakePipe、样本
├─ scripts\                         build / publish / stage-engine / smoke-test
├─ distribution\                    发行包模板（配置、模型清单）
└─ docs\                            实现版设计文档与 PIPE 接口核对
```

### 构建与发布

```powershell
& .\scripts\build.ps1 -Test          # 构建并跑测试
& .\scripts\publish.ps1              # 自包含发布 + 舞台 PIPE + 生成 ZIP
```

`publish.ps1` 调 `stage-engine.ps1` 从 `..\PIPE\dist\0.3.3\PIPE` 取引擎、`backends\`、默认权重，产物输出到 `artifacts\publish`，最终 ZIP 写入工作区根目录 `releases\`。

## 发行包（`releases/`）

| 文件 | 大小 | 内容 |
| --- | --- | --- |
| `PIPE-V0.3.3-win-x64.zip` | 约 5.4 GB | `PIPE/` 顶层目录：`PIPE.exe`、`PIPE-GUI.exe`、`_internal/`、`backends/`（Vulkan 推理组件）、`models/flux2-klein-4b/`（三个权重） |
| `ImageEdit-lite-V1.1.3-win-x64.zip` | 约 5.5 GB | 自包含 WPF 应用 + 内置 PIPE V0.3.3 + 后端 + 默认模型 |

约定：**发布压缩包只放 `releases/`，工程目录内不留压缩包；每次发布后删除该目录下的旧版本，只保留最新版。**

## 模型（`models/`）

`models/flux2-klein-4b/` 为默认模型的共享副本（约 5.0 GB）：

- `flux-2-klein-4b-Q4_0.gguf` — FLUX.2 Klein 4B 主模型（Q4_0 量化）
- `Qwen3-4B-Q4_K_M.gguf` — 文本编码器
- `flux2-vae.safetensors` — VAE

测试涉及 AI 生图/编辑时统一使用该目录下的本地模型；大型权重不重复复制进安装目录，允许用户在 GUI 中选择外部本地路径。

## 测试

| 工程 | 方式 | 说明 |
| --- | --- | --- |
| PIPE | pytest（`PIPE/tests`） | `unit` 模块边界、`integration` 完整 CLI/JSONL 工作流与工作进程、`benchmark` 大图与推理基准、`fixtures` 样本。默认离线、模拟后端；`PIPE_TEST_GGUF=1` 启用真实 GGUF 用例。 |
| ImageEdit-lite | xUnit + Windows 集成测试 | 选区校验、真实引擎链路、ONNX、任务终止与恢复；发行前用 `--smoke <图像>` 做窗口烟雾测试。 |

## 开发约定

见 [`AGENTS.md`](AGENTS.md)：

1. 只执行用户明确指定的步骤，范围外的改动留待指示。
2. AI 生图模型统一放根目录 `models/`。
3. 打包完成后的发行包放根目录 `releases/`，工程目录不存放。
4. `releases/` 只保留最新版本；当前版本为 PIPE `V0.3.3`、ImageEdit-lite `V1.1.3`，打包时核对版本信息与文件名。

## 备注

- `PIPE/dist/`、`ImageEdit-lite/artifacts/` 为本地构建产物，可删除后重建；`PIPE/cache/`、`.venv`、`.nuget`、`.dotnet-cli` 等已在 `.gitignore` 中排除。
- `verify-v03/flux-final` 与 `verify-v03/pytest-final` 是 V0.3 的验收输出目录，当前权限受限（仅可进入、不可读取），内容未纳入本说明。
- 工作区未初始化 Git，版本管理依赖手工打包与文档。
- 磁盘占用概览：`releases/` 约 11 GB、`models/` 约 5.0 GB、`ImageEdit-lite/` 约 1.2 GB、`PIPE/` 约 0.8 GB。
