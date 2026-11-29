# 默认配置

本目录说明默认值的来源和覆盖方式。运行默认值由各功能模块提供。`core.config.settings(path)` 读取配置文件并校验已使用的字段，`cli.parser.main` 再应用 CLI 覆盖。请求文件的同名任务字段优先于直接任务选项。

| 主要字段 | 默认值及用途 |
| --- | --- |
| `image.tileSize/memoryCacheMB` | 512 像素、256 MiB，用于像素块与内存 LRU。 |
| `workspace.maxCacheSizeMB/recoverUnsaved` | 20480 MiB、true，控制实例缓存预算和异常恢复。 |
| `telemetry.mode/intervalMs` | off、1000 ms，由 `telemetry.service.configuration` 规范化。 |
| `inference.defaultModel/idleTimeoutSeconds` | null、600 秒。后端模型参数由组件清单与请求合并。 |

保存自定义 JSON 后用 `pipe --config PATH ...` 指定。完整字段及样例见[技术设计](../../PIPE_技术设计.md#配置与预算)。
