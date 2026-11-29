# PIPE 引擎模块

`pipe_engine` 提供传统图像处理、AI 推理和运行监督。 [pipe_main.py](../pipe_main.py) 负责识别公开入口及内部工作进程入口。`__init__.py` 提供程序版本 `__version__`。业务分发、事件输出和版本提交由不同模块负责。

| 模块 | 主要职责 | 常用入口 |
| --- | --- | --- |
| [cli](cli/README.md) | argparse、单次命令、STDIO | `parser.main`、`commands.run`、`server.serve` |
| [protocol](protocol/README.md) | 请求校验、响应、事件、UTF-8 编解码 | `request.parse`、`response.response`、`events.event` |
| [core](core/README.md) | 任务、会话、工作进程、预算与恢复 | `Dispatcher.run`、`Task.run`、`Session` |
| [imaging](imaging/README.md) | IO、分块、预览、坐标和合成 | `io.load/save`、`BlockStore`、`Pyramid`、`compositor` |
| [algorithms](algorithms/README.md) | 传统工具和参数描述 | `registry.describe/execute` |
| [快照存储](imaging/README.md) | SQLite 图像快照与恢复检查点 | `Snapshots.add/retain/mark_saved` |
| [inference](inference/README.md) | 模型注册、能力检查和推理 | `Models.command/ai/generate` |
| [telemetry](telemetry/README.md) | 硬件采样与时序 | `Sampler.sample`、`Telemetry.configure` |

`gui.ManagedClient(workspace=None, executable=None)` 是测试与 Python 集成用的托管客户端。它创建 Job、读取消息队列，使用 `send` 发送带上下文的请求，并用 `stop(force=...)` 选择正常关闭或关闭 Job。实际 Windows 界面来自 [PIPE-GUI.cs](../build/PIPE-GUI.cs)。`gui.launch()` 查找并启动对应发行目录里的 GUI。

常用跨模块对象有 `Request`、`Task`、`Region`、`Version`、`BlockStore` 和 `Model`。分别承载请求、生命周期、坐标、已提交索引、像素或模型描述。全局参数及功能流程见 [使用指南](../README.md)与[技术设计](../PIPE_技术设计.md)。
