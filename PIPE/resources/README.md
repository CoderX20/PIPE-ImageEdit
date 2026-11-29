# 运行资源说明

本目录按默认值、结构描述和提示词组织开发资料。当前运行时直接使用代码中的默认值与校验逻辑。模型权重由用户本地管理，命令通过 `--config` 或 `--request` 引用具体文件。

| 分类 | 实际来源和入口 | 主要参数 |
| --- | --- | --- |
| [defaults](defaults/README.md) | `core.config.settings`、`telemetry.service.configuration` 及图像／推理模块 | 工作目录、图块、历史、资源与采样 |
| [schemas](schemas/README.md) | `protocol.request.parse`、`inference.manifest.parse`、`algorithms.registry.describe` | 协议主版本、模型能力、操作与区域 |
| [prompts](prompts/README.md) | `inference.manager.Models.generate` 将请求的 `prompt` 传给选定后端 | 指令文字、模型、推理与合成参数 |

相对模型组件路径以清单目录为基准。内置 FLUX 预设按工程或发行目录旁已存在的标准资产定位。配置优先级和目录约定见[技术设计](../PIPE_技术设计.md)。
