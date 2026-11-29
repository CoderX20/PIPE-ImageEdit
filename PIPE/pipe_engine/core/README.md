# 核心调度、任务与生命周期

核心统一管理请求分发、任务状态、会话版本、工作进程和缓存。可终止的计算交给子进程，主进程处理提交、事件和源文件发布。

| 文件与入口 | 参数与职责 |
| --- | --- |
| `dispatcher.py: Dispatcher(workspace, options, serve=False)` | 创建独立实例目录和模型注册表引用，扫描孤立缓存。`run(request, task)` 路由命令；`file_command` 管理单次临时会话；`session_command` 管理常驻会话。 |
| `session.py: Session(workspace, options, session_id=None, restored=None)` | 管理图像块、索引、预览、来源身份和保存点。 `open` 导入，`edit/ai_edit` 读取输入快照并返回独立结果快照，`save` 编码后发布。 `version(expected, require)` 校验基准版本，`remember()` 写恢复元数据。 |
| `task.py: Task(request, emit, session=None, log_level="info")` | `run` 发布生命周期事件。`cancel` 请求合作取消，`terminate` 关闭任务工作进程树。`check` 检查取消和超时，`guard` 再采样工作进程 RSS。 `commit(final=True)` 可把取消与提交互斥。 |
| `native_worker.py: run(task, root, operation, ...)` | 用实例内工作目录传递请求及结果。 `execute` 处理导入、预览、传统工具、AI 合成及编码。 `DisplayWorker` 复用负责视口读取的进程。 |
| `processes.py: ProcessTree(args, name=None, **kwargs)` | Windows 先挂起启动，再加入带关闭即终止限制的 Job。 `terminate` 关闭 Job，`finish` 等待进程退出。 `verify_owner(pid, created, name)` 校验 GUI 身份和引擎成员关系。 |
| `cache.py: Cache(root, recover_unsaved)` | 创建租约和所有权登记。 `clean` 处理孤立／恢复数据，`clean_session` 只删无版本引用的块，`claim` 移入恢复会话。 |
| `config.py: settings(path)` 和 `read_object(path)` | 读取本地 UTF-8 JSON，检查类型并应用默认值。 |
| `errors.py: EngineError`、`classify`、`exit_code` | 把资源、IO、模型、参数错误及终态转换为统一协议和 CLI 退出码。 |

`session_id` 是对外会话身份，`restored` 是从恢复区取得的目录。编辑需绑定 `baseVersion`，调用方通过 `image.retain` 确认检查点和保留集合后可重建显示缓存。 `timeoutMs` 以任务开始时刻为基准，`memoryLimitMB` 与全局内存限制同时存在时取较小值。工作目录默认预算为 20 GiB，完整配置见[技术设计](../../PIPE_技术设计.md#配置与预算)。

常驻实例的业务处理队列是串行的。状态、心跳和终止可在控制路径直接处理。回收前核对锁、PID 和创建时间，并检查重解析点。正常关闭清理工作目录，异常退出的脏会话可保留。 [集成说明](../../docs/README.md)
