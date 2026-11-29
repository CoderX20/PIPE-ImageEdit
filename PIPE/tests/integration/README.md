# 集成测试

集成测试通过实际 CLI、JSONL 服务和受控工作进程验证业务流程。每个测试使用独立临时目录，保留源图像。大图与耗时测试单独执行。

| 文件 | 覆盖与主要辅助入口 |
| --- | --- |
| [阶段 1–3](test_stage_1_to_3.py) | `cli(workspace, *args, code=0)` 调用发行入口脚本并检查退出码。 `Client.request(..., task=True)` 等待长任务终态。覆盖格式、中文路径、TIFF 页、EXIF、ROI、瓦片、15 步历史和原子保存。 |
| [推理与监控](test_inference_telemetry.py) | `model_file(tmp_path, profile, bad=False)` 生成小型 ONNX 图和清单。验证恢复、抠图、后端失败回滚、硬件模式以及真实 FLUX 局部像素保护。 |
| [托管生命周期](test_managed_lifecycle.py) | `running_processes(client, task)` 按任务查询所属进程树，`gone(rows)` 以 PID 和创建时间核对退出。覆盖强杀 GUI／引擎、断开 stdin、两个实例隔离、恢复、配额、锁、身份复用和磁盘满故障注入。 |

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/integration
$env:PIPE_TEST_GGUF = '1'
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q -s tests/integration/test_inference_telemetry.py -k local_flux
Remove-Item Env:PIPE_TEST_GGUF
```

Windows Job Object 用例要求 Windows。ONNX 用例需要 CPU provider。真实 GGUF 用例还需工作区已存的 FLUX 权重和 SD CLI。 [基准测试](../benchmark/README.md)
