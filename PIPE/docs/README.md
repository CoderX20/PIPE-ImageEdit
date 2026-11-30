# PIPE 集成说明

PIPE V0.3.2 的 `ai.run` 支持无符号 8 位和 16 位灰度图。提交 RGB/RGBA 结果时，`invalidatedRegion.type` 返回 `full`。抠图保留灰度，只合成透明通道。

`preserveOriginalStyle`、`composition.alignment` 和 `composition.enableFeather` 分别控制保真提示词、ECC 和羽化。默认注入保真提示词、开启 ECC，并按后端原有半径羽化。局部编辑只写入原选区。CLI 可用 `--no-preserve-original-style` 和 `--no-enable-feather`。

Windows x64 发行包内置 FLUX.2 Klein 4B。可通过本地模型清单注册 Klein 9B 或兼容的完整微调权重，编码器分别使用适配的 Qwen3 4B 或 Qwen3 8B。LoRA 需要兼容的后端和基础模型。9B 和 LoRA 的实际推理在本次发行中尚未验证。

基础命令和全部 CLI 参数见[使用指南](../README.md)。引擎内部执行与模块边界见[技术设计](../PIPE_技术设计.md)。

Windows 发行包包含 `PIPE.exe` 和参考界面 `PIPE-GUI.exe`。参考界面提供预览、锐化、另存为、撤销重做、会话恢复、资源查询和任务控制。独立 CLI 的图像、AI 和硬件命令示例见项目根目录 README。

## 托管启动

GUI 用 Windows Job Object 管理引擎与工作进程。创建 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 且禁止脱离，启动时暂停 PIPE，加入 Job 后恢复。GUI 持有唯一不可继承的 Job 句柄，并向引擎传入 `--owner-pid`、`--owner-created`（UTC Unix 秒）和 `--owner-job`。启用 `--heartbeat` 时每两秒发送 `engine.heartbeat`。引擎确认所有者身份和 Job 成员关系后通过 `engine.ready` 返回 `managed: true`。外部 GUI 可参考 `build/PIPE-GUI.cs`。

向 stdin 写入 UTF-8 JSONL，在独立读取线程中逐行消费 stdout。stderr 用于诊断。每个请求使用唯一 `requestId`。长任务先收到含 `taskId` 的确认，随后收到一个终态 `task.completed`、`task.failed` 或 `task.cancelled`。任务成功后返回候选快照 ID。GUI 或其他调用方通过 `image.retain` 确认当前快照及需要保留的其他快照。预览通过文件路径交接，读出预览后及时关闭文件句柄。

```jsonl
{"protocolVersion":"1.1","requestId":"open-1","command":"image.open","parameters":{"input":"D:/扫描.png"}}
{"protocolVersion":"1.1","requestId":"edit-1","command":"edit.run","sessionId":"由打开确认返回","baseVersion":1,"parameters":{"operation":"sharpen","timeoutMs":30000}}
{"protocolVersion":"1.1","requestId":"retain-1","command":"image.retain","sessionId":"由打开确认返回","baseVersion":2,"parameters":{"retainVersions":[1,2]}}
{"protocolVersion":"1.1","requestId":"cancel-1","command":"task.cancel","parameters":{"taskId":"由任务确认返回"}}
{"protocolVersion":"1.1","requestId":"terminate-1","command":"task.terminate","parameters":{"taskId":"由任务确认返回"}}
{"protocolVersion":"1.1","requestId":"shutdown-1","command":"engine.shutdown"}
```

正常退出时等待 `engine.shutdown` 事件和进程退出。取消遇到无响应的后端时，可由用户强制终止对应任务。整个引擎无响应时关闭本实例 Job。进程被系统结束后，界面显示中断状态，已确认的恢复检查点保留。使用 `engine.processes` 查看实例、任务、PID、创建时间与 RSS。

## 恢复、清理与预算

异常退出后，同一工作区的下次启动会核对实例锁、PID 和创建时间，再清理孤立工作区。恢复项由 `session.list` 或 `cache.info` 返回，使用 `session.recover` 携带 `recoveryId` 取得新会话 ID。恢复后以该图像为新一轮历史的起点，可继续编辑或直接另存为。

```powershell
PIPE.exe cache info --output-format json
PIPE.exe cache clean --scope unused --dry-run true
PIPE.exe cache clean --scope unused --dry-run false
PIPE.exe cache clean --scope recovery --dry-run false --confirm-discard true
```

`unused` 处理已退出实例，活跃实例和保留的显示文件会跳过。常驻模式下，`session` 清理 SQLite 版本索引中无引用的像素块，可用 `sessionId` 限定一个活跃会话。恢复数据需要明确确认才能删除。`reclaimedBytes` 记入实际回收空间，失败路径和原因随报告返回。默认实例工作区预算为 20 GiB，可通过 `workspace.maxCacheSizeMB` 修改。活跃快照占用计入此预算。`--memory-limit-mb` 和任务参数 `memoryLimitMB` 按采样的工作进程树 RSS 控制任务。显存上限由支持该配置的模型后端执行。任务超时与资源不足分别返回 `TIMEOUT`、`RESOURCE_EXHAUSTED` 或 `DISK_FULL`，并清理未提交的工作文件。

常驻硬件监控使用 `telemetry.configure` 切换 `off`、`task`、`always`。周期采样最低 500 ms，首次无速率或设备不提供数据时对应字段为 `null`。显示像素和推理输入输出使用文件交接。

Windows Job Object 的生命周期和进程树语义见 [微软文档](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)。
