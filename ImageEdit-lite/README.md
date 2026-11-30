# ImageEdit-lite

ImageEdit-lite 是 Windows x64 的本地图像编辑器。WPF 界面负责预览、选区和最多 15 步编辑历史，随附的 PIPE V0.3.1 负责图像计算、文件写入和快照存储。

V1.1.2 的局部 AI 支持像素或百分比外扩，默认 16 px。保真提示词、ECC 配准及边缘羽化可独立控制。背景编辑使用「自定义指令」。

「资源与缓存」按类别展示缓存容量、磁盘余量及可清理空间。清理后显示实际释放量、跳过量、耗时和失败项。

## 使用

1. 将便携 ZIP 解压到可写的目录，双击 `ImageEdit-lite.exe`。也可将图像拖到窗口或 EXE 图标上。
2. 打开图像，选择全图、矩形或多边形范围，在右侧应用传统或 AI 工具。
3. 可撤销和重做已提交的编辑。使用“保存”更新当前文件，或通过“另存为”选择输出路径、格式和编码参数。

支持 PNG、JPEG、TIFF、BigTIFF、BMP 和 WebP，具体编码限制由 PIPE 返回。多页 TIFF 可按页打开，单页输出使用单独的目标路径。发行包自带 FLUX.2 Klein 4B 和配套编码器、VAE。在“设置 → 模型管理”可逐个添加、编辑或注销本地 GGUF、Safetensors 或 ONNX 模型。表格显示静态检查状态，悬停可查看主权重路径。局部 AI 保留原像素比例，必要时补边，模型输入和输出尺寸相等。可重试的配准失败会自动重新生成一次。缺少配准锚点或重试仍失败时保留上一版本。

硬件面板用趋势图显示采集数据。软件设置提供采样方式、标准和节省内存预设，以及应用设置时重启引擎的选项。

## 构建与验证

在工程目录用 PowerShell 运行，开发 SDK 版本由 `global.json` 指定。默认使用工作区相邻的 PIPE V0.3.1 发行目录。

```powershell
.\scripts\build.ps1 -Test
.\scripts\publish.ps1
```

已有依赖缓存时，两条命令均可加 `-NoRestore`。发布脚本将自包含 Windows x64 应用、PIPE、离线推理后端及默认权重放到 `artifacts/publish`，通过引擎集成测试后在工作区根目录的 `releases/` 生成带版本号的 ZIP64 发行包。

```powershell
.\scripts\smoke-test.ps1 -EnginePath "D:\ImageEdit-lite\engine\PIPE.exe"
```

用小型 PNG、JPEG 或 BMP 执行窗口烟雾测试时，可向已解压程序传入 `--smoke <图像绝对路径>`。程序启动隐藏窗口并检查打开、预览、锐化、撤销及正常关闭。退出码 0 表示通过。

## 工程目录

- `src/ImageEditLite.App` 包含 WPF 界面、视口和应用交互。
- `src/ImageEditLite.Core` 包含图像会话和选区验证。
- `src/ImageEditLite.Infrastructure` 包含 JSONL 协议、Job Object 托管和便携目录。
- `tests` 包含选区验证、真实引擎、ONNX、任务终止和恢复测试。

设计资料在 `docs`。协议差异见 [PIPE 接口核对](docs/pipe-contract-notes.md)。
