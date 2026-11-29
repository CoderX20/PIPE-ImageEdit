# CLI 与 STDIO 入口

CLI 和常驻服务把外部参数转换为核心 `Request`。单次命令以进程退出码表达最终状态。常驻模式通过 JSONL 返回同步响应或长任务事件。

| 文件与入口 | 实现要点 |
| --- | --- |
| `parser.py: command_parser()` | 用 argparse 组装公共选项、命令组、叶子命令和服务参数。命令列表来自 `Dispatcher` 的 `CLI` 常量。 |
| `parser.py: main(argv=None)` | 读取 CLI、JSON 配置及任务文件，合并优先级，选择 `run`、`monitor` 或 `serve`。`argv` 是去掉可执行文件名的参数序列。 |
| `commands.py: run(dispatcher, command, params, mode)` | 把一次调用封装为 CLI 请求。长任务在 JSONL 下先输出确认再发事件。函数负责关闭分发器并返回退出码。 |
| `commands.py: output(value, mode)`、`write_jsonl(value)` | 分别负责三种输出格式和 UTF-8 JSONL 刷新。文本错误输出到 stderr。 |
| `commands.py: monitor(dispatcher, mode, interval)` | 连续采样，`interval` 单位毫秒。Ctrl+C 退出并释放采样器。 |
| `server.py: serve(dispatcher, source=None, sink=None, owner=None, heartbeat=False)` | 默认使用二进制 stdin/stdout。业务命令入单线程队列，独立写线程发布完整行。控制请求在读循环响应，所有者监督另有线程。 |

`mode` 值为 `text/json/jsonl`。服务固定 JSONL。请求 JSON 中的相同任务字段覆盖叶子选项。进程所有者参数是 PID、UTC Unix 创建时间和 Job 名称；验证通过后才能启用托管模式。参数全集、示例和退出码见[使用指南](../../README.md)。服务控制与协议边界见[协议模块](../protocol/README.md)。
