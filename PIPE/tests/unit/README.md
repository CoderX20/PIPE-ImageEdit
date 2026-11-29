# 单元测试目录

本目录用于存放独立于完整编排的模块测试。当前函数级故障注入和最小样本验证随[集成测试](../integration/README.md)组织。

优先选择可确定的边界。 `parse_region(spec, width, height)` 可用小画布检查半开区间、自交和越界。 `base.validate(schema, values)` 可检查范围、类型与非法字段。 `History.move(direction)` 可在临时 SQLite 上验证前进和回退。无损像素结果可直接逐值比对；数学滤波的局部数值用其容许误差比较，选区外逐值比较。故障注入使用 pytest 的 `tmp_path` 或 `monkeypatch`，将磁盘和进程副作用留在临时环境。
