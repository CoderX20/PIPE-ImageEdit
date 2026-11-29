# 测试样本

样本用于复现文件 IO、中文路径、颜色与位深、局部修改和预览性能。可重复边界样本由测试参数生成。现有照片集中在[图像样本目录](image/README.md)。

- `test_stage_1_to_3.py` 在 `tmp_path` 中创建灰度 16 位、透明度、方向及 ICC 样本，使用固定数据生成参数。
- `test_inference_telemetry.model_file(tmp_path, profile, bad=False)` 创建可实跑的 ONNX 图和清单。 `profile` 为 `rgb` 或 `matte`，`bad` 用于生成失败场景。
- `scan_io.make_scan(path, width, height, dtype, channels, compression, big)` 以固定随机种子生成大图 TIFF，示例取不同位深、尺寸和压缩。 [基准测试](../benchmark/README.md)

保存测试写到独立临时路径。样本分发前确认来源和授权。
