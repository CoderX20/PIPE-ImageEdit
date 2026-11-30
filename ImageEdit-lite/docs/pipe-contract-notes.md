# PIPE 接口核对

ImageEdit-lite V1.1.2 对接 PIPE V0.3.1 或更新版本。命令、参数、能力与任务时序以实际 PIPE 为准。依据为 [PIPE 协议文档](../../PIPE/pipe_engine/protocol/README.md)、[集成说明](../../PIPE/docs/README.md)和实际集成测试。

| GUI 功能 | PIPE 约定 |
|---|---|
| 托管启动 | 将挂起的 PIPE 加入 Windows Job，再恢复执行，同时传入 `--owner-pid`、`--owner-created` 和 `--owner-job`。检查 `engine.ready` 的 `managed` 字段。 |
| 任务 | 长任务先返回 `taskId`，随后发出一个终态。查询、取消、强制终止和心跳使用独立控制请求。 |
| 图像展示 | 显示文件经路径交接。瓦片用 `level/col/row` 请求，返回该层级的 `x/y` 和实际尺寸。新显示请求与编辑共享业务队列，编辑期间可浏览已接收的预览和瓦片。 |
| 传统编辑 | 从 `edit.describe` 读取参数范围、位深和选区类型。整幅裁剪会保留现有尺寸，由 GUI 在提交前作为无变化处理。 |
| 历史和输出 | 编辑成功返回候选快照。GUI 维护最多 15 步历史，用 `image.retain` 提交选中的快照和保留集。以引擎返回的 `version`、`savedVersion`、`dirty` 更新界面。多页 TIFF 的单页输出使用独立文件。当前引擎要求保存带 Alpha 的图像时选择兼容格式。 |
| 模型 | 通过 `model.list` 读取模型状态，通过 `ai.list` 读取可执行操作。模型管理支持逐个添加、编辑和注销，并可选择配套组件。文本编辑模型要求提供非空提示词。ONNX 适配器按现有模型输入签名工作。 |
| AI 编辑 | GUI 显式提交 `preserveOriginalStyle`、`composition.alignment` 和 `composition.enableFeather`。三项独立，默认开启。局部回填遵守原选区边界。 |
| 配置和工作区 | 使用实际 `--config` 和 `--workspace`。性能配置下次启动时生效，硬件采样使用 `telemetry.configure` 即时生效。启动恢复和缓存清理由引擎处理。GUI 解析 `cache.info` 和 `cache.clean` 后展示中文字段、容量和失败明细。 |

便携发布附带引擎、推理后端、.NET 桌面运行时及 FLUX.2 Klein 4B 权重。直接选文件时，GUI 通过 `model.inspect_file` 识别模型，通过 `model.add` 验证并注册。模型输入输出尺寸一致，补边在回填前按原坐标裁去。局部对齐失效会返回 `AI_ALIGNMENT_FAILED`。灰度图可直接传给 `ai.run`。提交 RGB/RGBA 结果时引擎返回整图失效，抠图则保留灰度并写入透明通道。

模型管理使用随包 PIPE V0.3.1 提供的新增命令 model.config 和 model.update。编辑读取原始清单，保留模型 ID，校验候选清单后在 SQLite 事务中替换注册路径。更新失败时旧记录仍有效。较早构建的独立 PIPE V0.3.1 可继续用于传统工具和已有模型，管理操作需使用支持更新命令的构建。
