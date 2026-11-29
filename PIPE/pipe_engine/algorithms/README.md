# 传统图像算法

六项传统工具由 `registry.TOOLS` 维护计算类型和参数约束。命令层用 `edit.list` 查询名称，用 `edit.describe` 获取 JSON Schema、支持的区域和位深。后端计算读取已提交块并返回新块与元数据，由核心负责版本提交。

| 入口 | 职责 |
| --- | --- |
| `base.number/choice`、`base.validate(schema, values)` | 建立参数描述，校验范围、有限数值和枚举类型并填充默认值。未知算法字段会返回参数错误。 |
| `registry.describe(operation)` | 返回名称、计算类型、位深、区域、JSON Schema 和降噪方法各自的位深。 |
| `registry.execute(operation, source, region, parameters, store, staged, task)` | 以 `Version` 和 `Region` 为输入，按图块调度，返回 `(meta, blocks)`。 `staged` 用于登记新块，`task` 提供阶段与进度接口。 |
| `halo_for/filtered` | 为邻域计算补齐像素并执行滤波。方法所需半径决定读取窗口，局部提交仅写目标区域。 |
| `contrast_tables/apply_tables` | 全图网格统计并生成 CLAHE 查表，按原图位置插值。 |
| `crop/mosaic` | 裁剪重建画布；马赛克按全图原点对齐后计算块均值。 |

| 操作 | 参数与范围 | 关键行为 |
| --- | --- | --- |
| `sharpen` | `amount=1`（0–10）、`radius=1.5`（0.1–100 像素）、`threshold=0`（0–255） | 高斯差分锐化。阈值按 8 位尺度输入，再换算到实际位深。 |
| `contrast` | `factor=1`（0–10），`method=linear/clahe` | 线性对比度以中灰为中心。CLAHE 中 `factor` 调整裁剪上限。 |
| `color_balance` | `red/green/blue` 各默认 1，范围 0–10 | RGB 增益单独应用，Alpha 保持。 |
| `denoise` | `method=bilateral/median/gaussian/nlm`，`strength=10`（0–100） | 0 保留像素。高斯标准差为强度除以 10，中值强度超过 10 时用 5×5，否则 3×3。NLM 仅支持 8 位。 |
| `crop` | 参数对象为空或省略，区域为全图或矩形 | 画布变更后重新计算块坐标；其他工具也支持多边形。 |
| `mosaic` | `blockSize=16`（整数 1–2048） | 边长单位为原图像素，块值取样本均值。 |

除裁剪外默认使用 8 或 16 位无符号灰度／RGB 工作数据；色彩平衡须具有三个颜色通道。写回时按目标位深取整并裁剪值域，保护选区外像素及原有 Alpha。调用示例见[使用指南](../../README.md#传统编辑)。
