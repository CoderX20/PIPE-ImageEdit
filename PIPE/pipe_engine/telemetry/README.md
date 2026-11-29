# 遥测服务

遥测将硬件采样与图像计算分开。采样数据本地生成，可以在独立 CLI 查询或用常驻服务事件接收。

| 入口 | 职责 |
| --- | --- |
| `metrics.Sampler(workspace)`、`sample(metrics=METRICS)` | 获取 CPU、内存、进程树、磁盘、工作区、GPU 和显存数据。磁盘速率用相邻计数与单调时钟差计算，CPU 速率也需采样基线。 `close()` 释放 NVML。 |
| `service.configuration(params)` | 校验并补足模式、采样间隔和指标名称，返回规范化对象。 |
| `service.Telemetry(workspace, settings, emit)` | 在条件变量驱动的独立线程采样。 `configure(params)` 动态合并设置；`task(value)` 记录长任务；`run()` 采样并发送；`close()` 等待线程退出。 |

`mode` 为 `off`（默认）、`task` 或 `always`。 `intervalMs` 取 500–10000，默认 1000。 `metrics` 接受 `cpu`、`memory`、`gpu`、`vram`、`disk`、`process`、`workspace`。 `gpu` 与 `vram` 共用设备数组 `gpus`，字节数使用原始字节单位。不可获得的指标为 `null`。进程 CPU 百分比按单逻辑核解释，整机 CPU 按总体比例解释。

```json
{"protocolVersion":"1.0","requestId":"h1","command":"telemetry.configure","parameters":{"mode":"task","intervalMs":500,"metrics":["cpu","vram","process"]}}
```

硬件事件 `hardware.metrics` 对应硬件快照。`model.metrics` 由推理模块发送，用于模型、种子和推理时间。采样开关独立于任务的预算监督。 [NVIDIA 采样实现](providers/README.md)
