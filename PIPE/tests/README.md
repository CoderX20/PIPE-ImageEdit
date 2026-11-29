# 测试目录

**职责与目标**

组织单元、集成、性能基准测试及测试样本。

**实现思路**

按 unit、integration、benchmark、fixtures 分类维护。

## 测试层次

- [unit](unit/README.md)验证模块边界条件和确定性逻辑。
- [integration](integration/README.md)用 CLI、JSONL 和工作进程验证完整工作流。
- [benchmark](benchmark/README.md)运行大图、资源使用和推理基准。
- [fixtures](fixtures/README.md)集中管理可复用样本。

## 执行策略

使用 pytest。单元和常规集成测试默认用离线样本及模拟后端。需要真实模型、特定 GPU 或大文件的场景单独运行，并记录运行环境。每个测试使用独立工作目录，覆盖正常路径、失败和取消后的状态。

`tests/integration/test_stage_1_to_3.py` 的 `cli(workspace, *args, code=0)` 和 `Client` 可复用以测试公开协议。命令参数用 `*args` 传入，`code` 指定预期退出码。常规集成测试还包含小型 CPU ONNX 模型，设置 `PIPE_TEST_GGUF=1` 可额外执行本地真实 GGUF 用例。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/integration
```
