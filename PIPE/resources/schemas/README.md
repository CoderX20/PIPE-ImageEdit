# 接口校验描述

当前对外参数的校验由代码完成。该目录说明有效数据的来源，供客户端生成表单或编写调用校验。

| 范围 | 主要函数和参数 |
| --- | --- |
| JSONL 请求 | `protocol.request.parse(value)` 检查请求对象、`protocolVersion`、`requestId`、`command`、`parameters` 和可选会话 ID。 |
| 模型清单 | `inference.manifest.parse(data, root)` 校验组合、组件路径及能力。`model validate` 进一步探测实际运行组件。 |
| 传统工具 | `algorithms.registry.describe(operation)` 返回 JSON Schema 及位深和区域信息。 `base.validate` 检查类型、范围和未知字段。 |
| 选区 | `imaging.region.parse_region(spec, width, height)` 根据实际原图尺寸验证矩形和多边形。 |

```powershell
pipe edit describe --operation sharpen --output-format json
pipe ai describe --operation custom --output-format json
```

第一条查询包含 `schema.properties`，第二条查询报告已启用模型与所需能力。 [协议结构](../../pipe_engine/protocol/README.md) · [模型清单示例](../../pipe_engine/inference/backends/README.md)
