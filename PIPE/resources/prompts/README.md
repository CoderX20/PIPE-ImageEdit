# 推理提示词

生成式编辑的指令来自调用者。真实 GGUF 请求需通过 CLI `--prompt TEXT` 或请求 JSON 中的 `prompt` 提供有效文本。`Models.generate` 验证字符串并按能力选取适配器。 `sd_cpp.infer` 用独立参数传给本地 `sd-cli`，后端类型决定参考图或输入图的用法。

ONNX 配置使用图像张量，并要求提示词为空。选择 `restore`、`custom` 等操作会筛选模型能力。当前项目的提示词示例由文档给出，运行时没有模板替换步骤。GGUF 的 `negativePrompt` 用于支持该字段的非 FLUX 配置。

```json
{"operation":"custom","modelId":"flux2-klein-4b","prompt":"Make the object blue while preserving the composition","inference":{"width":256,"height":256,"steps":4,"seed":42}}
```

完整图像路径、选区及合成例子见[使用指南](../../README.md#ai-推理和模型管理)。
