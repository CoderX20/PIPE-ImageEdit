# JSONL 通信协议

协议用于文件调用之外的会话、任务、模型和遥测控制。每行是一个 UTF-8 JSON 对象，随换行刷新。通过路径载入预览和瓦片。一个连接内的请求 ID 须唯一，客户端按 ID 关联响应与事件。

| 入口 | 职责和参数 |
| --- | --- |
| `request.parse(value)` | 要求字典、非空 `requestId` 与 `command`、形如 `1.数字` 的 `protocolVersion`。`parameters` 默认为对象；`sessionId` 可选非空字符串。版本校验由会话按命令执行。 |
| `Request(id, command, params, session, base)` | 封装校验后的请求。 `base` 对应顶层 `baseVersion`。 |
| `response.response(request_id, result=None, error=None)` | 输出 `protocolVersion/requestId/ok` 加 `result` 或 `error`。 |
| `events.event(name, data, **context)` | 输出事件名、UTC ISO 时间戳和 `data`。关联的非空 `requestId/taskId/sessionId` 放在顶层。 |
| `transport.decode(line)` 与 `encode(message)` | 二进制 UTF-8 解码和单行编码。校验 JSON 及有限数值。 |

```jsonl
{"protocolVersion":"1.1","requestId":"r1","command":"image.open","parameters":{"input":"D:/work/input.png"}}
{"protocolVersion":"1.1","requestId":"r1","ok":true,"result":{"taskId":"t1","sessionId":"s1"}}
{"protocolVersion":"1.1","event":"task.completed","timestamp":"2026-11-25T00:00:00+00:00","requestId":"r1","taskId":"t1","sessionId":"s1","data":{"sessionId":"s1","version":1}}
{"protocolVersion":"1.1","requestId":"r2","command":"edit.run","sessionId":"s1","baseVersion":1,"parameters":{"operation":"sharpen","region":{"type":"full"},"parameters":{"amount":1.5}}}
```

| 命令类别 | 约定 |
| --- | --- |
| 长任务 | `image.open/convert/preview/tile/save/save_as`、`edit.run`、`ai.run`。先确认，随后发送 `task.started`、阶段或进度，最终是 `task.completed/failed/cancelled` 中一个。 |
| 会话与模型 | `image.close`、`image.retain`、`session.list/recover`、`model.load/unload`。编辑需要 `sessionId` 与 `baseVersion`，查询和保存按命令消费上下文。恢复用 `parameters.recoveryId`。 |
| 控制 | `task.status/cancel/terminate` 使用 `parameters.taskId`；`engine.processes` 查询 PID、身份和任务；`engine.heartbeat` 刷新心跳；`engine.shutdown` 关闭；`telemetry.configure` 调整模式。 |
| 更新事件 | `model.status`、`model.metrics`、`hardware.metrics`、`cache.cleaned`、`resource.warning`、`task.terminating` 与引擎启动和退出事件。 |

`progress` 为 0–1 或 `null`，耗时字段以毫秒表示。错误包含 `code/message/details/retryable`。收到确认后等终态才使用其结果。

模型管理命令沿用协议 1.x。 `model.list` 接受可选的 `check: true`，返回静态检查结果和解析后的 `weightsPath`。 `model.config` 使用 `id` 读取已注册条目的原始 `manifest` 及其 `manifestDirectory`。 `model.update` 接受 `id` 和候选 `manifest` 文件路径，校验通过后在 SQLite 事务中替换注册路径。 `model.add` 与 `model.update` 都接受可选的 `portable: true`，将清单路径按工作区相对存储。清单内组件路径仍以清单目录为基准。 `model.remove` 只注销记录。

`edit.run` 和 `ai.run` 在成功时返回独立快照，原恢复检查点保持原值。调用 `image.retain` 时用顶层 `baseVersion` 指定新检查点，用 `parameters.retainVersions` 提交仍需保留的其他快照 ID。引擎原子更新检查点并释放其余快照。GUI 自行决定何时调用它以接受结果、撤销或重做。`image.info`、`image.preview`、`image.tile` 和保存命令可通过 `baseVersion` 读取明确指定的快照，省略时读取检查点。未知快照返回 `STALE_VERSION`。无会话的文件式编辑直接写到指定输出路径。读写示例及宿主退出约定见[集成说明](../../docs/README.md)。
