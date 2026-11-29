"""Optional NVML instrumentation for NVIDIA devices."""


class Nvidia:
    def __init__(self):
        self.api = None
        try:
            import pynvml as nv
        except (ImportError, OSError):
            return
        try:
            nv.nvmlInit()
            self.api = nv
        except nv.NVMLError:
            pass

    def read(self):
        nv = self.api
        if nv is None:
            return None

        def sample(call, *args):
            try:
                return call(*args)
            except nv.NVMLError:
                return None

        count = sample(nv.nvmlDeviceGetCount)
        if count is None:
            return None
        devices = []
        for index in range(count):
            device = sample(nv.nvmlDeviceGetHandleByIndex, index)
            if device is None:
                continue
            memory = sample(nv.nvmlDeviceGetMemoryInfo, device)
            usage = sample(nv.nvmlDeviceGetUtilizationRates, device)
            name = sample(nv.nvmlDeviceGetName, device)
            watts = sample(nv.nvmlDeviceGetPowerUsage, device)
            devices.append(dict(index=index, name=name.decode("utf-8", "replace") if isinstance(name, bytes) else name,
                                usagePercent=getattr(usage, "gpu", None),
                                vramTotalBytes=getattr(memory, "total", None),
                                vramUsedBytes=getattr(memory, "used", None),
                                temperatureC=sample(nv.nvmlDeviceGetTemperature, device, nv.NVML_TEMPERATURE_GPU),
                                powerWatts=watts / 1000 if watts is not None else None))
        return devices

    def close(self):
        if self.api is not None:
            try:
                self.api.nvmlShutdown()
            except self.api.NVMLError:
                pass
            self.api = None
