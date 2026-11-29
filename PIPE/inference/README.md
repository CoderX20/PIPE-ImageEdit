# 本地模型与推理

推理模块把用户选择的操作映射为本地模型能力。模型清单定义适配配置和文件，模型管理器决定生命周期与调度，后端返回图像或概率图供图像模块合成。

| 入口 | 职责和参数 |
| --- | --- |
| `manifest.parse(data, root, manifest=None)`、`from_file(path)` | 解析版本、标识、架构、后端、能力、组件和任意支持的默认值。 `root` 是相对组件路径的基准。 |
| `manifest.builtin(root)`、`Model.info()` | 发现工程或发行目录旁的 FLUX 预设，输出结构化模型信息。 |
| `manager.Models(registry, options)` | 使用实例缓存根下的公共 SQLite 注册表。 `list/find/info/command` 实现模型查询、校验、添加、注销及加载状态。 |
| `Models.ai(params, operation)` | 选择 `modelId` 或 `manifest`，再检查操作与可用能力是否相交。 |
| `Models.generate(model, operation, params, source, mask, folder, task)` | 按模型要求准备局部图像，使用独立后端推理，返回生成数组、Alpha 模式标记和指标。 `source` 是归一化 RGB 上下文，`mask` 表示授权区域。 |
| `Models.load_onnx/expire/close` | 复用一个持久 ONNX 工作进程，空闲到期释放。 |
| `worker.load(request)`、`worker.main()` | 在子进程加载并校验 ONNX 单输入单输出，读取或写入临时 NumPy 文件。 |

模型清单字段包括 `schemaVersion`（默认 `1.0`）、`id`、`backend`、`format`、`architecture`、`profile`（缺省时用架构名）、`files`、`capabilities`、`defaults` 和 `options`。ID 由字母、数字、点、短横线和下划线组成，最多 80 字符，首字符为字母或数字。组件文件须为本地路径。注册和注销仅操作登记信息，保留源文件。

`restore` 接受恢复、修补或图生图能力，`custom` 接受指令编辑或图生图能力。 `remove_object/remove_watermark` 使用修补或指令编辑；`replace_object/replace_background` 使用指令编辑；`remove_background` 使用分割或抠图。设备、推理范围和完整清单样例见[后端适配器](backends/README.md)。
