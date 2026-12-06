# Windows x64 发行构建

在项目根目录运行以下命令。构建使用现有虚拟环境和 Windows .NET Framework 4.x 的 x64 C# 编译器。

```powershell
.\build\build-windows.ps1
```

发布 PIPE V0.3.3 时使用版本化目录。

```powershell
.\build\build-windows.ps1 -DistPath .\dist\0.3.3
```

默认输出 `dist/PIPE/`，可用 `-DistPath` 与 `-WorkPath` 指定目录。请保留整个发行目录的结构。`PIPE.exe` 提供独立 CLI 与常驻服务，`PIPE-GUI.exe` 提供 Windows Forms 参考界面，`_internal/` 包含 Python 运行时、libvips 和依赖。ONNX Runtime 和 NVIDIA 监控支持由构建环境的依赖决定。默认模型 `flux2-klein-4b` 的三个权重文件位于发行目录的 `models/`，Vulkan 推理组件位于 `backends/`。首次运行时会创建同级 `cache/`。

`build-windows.ps1` 调用 `PIPE.spec` 收集运行库与依赖元数据，再用 C# 编译器生成 `PIPE-GUI.exe`。`PIPE-GUI.cs` 中 `Engine.Send` 写入 JSONL，`Engine.Force` 关闭当前 Job，`Editor` 将响应和事件映射到界面状态。GUI 自检参数为 `--smoke [workspace]`，第二个参数可单独指定缓存目录。

## 验证

在 Windows x64 解压后以普通用户运行。使用干净、断网的系统复测同一发行目录。

```powershell
.\PIPE.exe --version
.\PIPE.exe image info --input "D:/扫描.png" --output-format json
.\PIPE.exe image convert --input "D:/扫描.png" --output "D:/输出.tif"
.\PIPE.exe backend validate --id onnx --output-format json
.\PIPE.exe model validate --id flux2-klein-4b --output-format json
$gui = Start-Process .\PIPE-GUI.exe -ArgumentList '--smoke' -WindowStyle Hidden -PassThru -Wait
$gui.ExitCode
```

GUI 冒烟在隐藏窗口中验证托管启动、JSONL 握手和正常关闭。退出码 0 表示通过。手动验收可打开样本、锐化、撤销并另存。

发行包 `PIPE-V0.3.3-win-x64.zip` 存放在工作区根目录的 `releases/`，压缩包顶层目录为 `PIPE/`。

额外的进程生命周期和大图基准在项目源代码中运行。设置 `PIPE_TEST_GGUF=1` 会启用真实 FLUX 小图测试。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q -s tests/integration
.\.venv\Scripts\python.exe -B tests/benchmark/scan_io.py --sample tests/fixtures/image/T01_0008.jpg
```

发行结构参考 [PyInstaller onedir 文档](https://pyinstaller.org/en/stable/spec-files.html)。
