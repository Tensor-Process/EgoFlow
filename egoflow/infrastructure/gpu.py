"""Read GPU-wide utilization and per-process NVML memory without importing Torch."""

import importlib
import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class GpuMemory:
    uuid: str
    name: str
    total_bytes: int
    free_bytes: int
    process_memory: dict[int, int] | None
    index: int | None = None
    utilization_percent: int | None = None

    def process_bytes(self, host_pid: int | None) -> int | None:
        # A container PID may belong to an unrelated process on the host.
        if host_pid is None or self.process_memory is None:
            return None
        return self.process_memory.get(host_pid)


class NvmlGpuProbe:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    def snapshot(self) -> list[GpuMemory]:
        with self._lock:
            nvml = importlib.import_module("pynvml")
            nvml.nvmlInit()
            try:
                devices = []
                for index in range(nvml.nvmlDeviceGetCount()):
                    handle = nvml.nvmlDeviceGetHandleByIndex(index)
                    memory = nvml.nvmlDeviceGetMemoryInfo(handle)
                    try:
                        utilization: int | None = int(
                            nvml.nvmlDeviceGetUtilizationRates(handle).gpu
                        )
                    except nvml.NVMLError:
                        utilization = None
                    usage_map: dict[int, int] = {}
                    try:
                        for p in nvml.nvmlDeviceGetComputeRunningProcesses(handle):
                            if p.usedGpuMemory is not None and 0 <= p.usedGpuMemory <= memory.total:
                                usage_map[int(p.pid)] = int(p.usedGpuMemory)
                    except nvml.NVMLError:
                        usage: dict[int, int] | None = None
                    else:
                        usage = usage_map
                    devices.append(
                        GpuMemory(
                            uuid=str(nvml.nvmlDeviceGetUUID(handle)),
                            name=str(nvml.nvmlDeviceGetName(handle)),
                            total_bytes=int(memory.total),
                            free_bytes=int(memory.free),
                            process_memory=usage,
                            index=index,
                            utilization_percent=utilization,
                        )
                    )
                return devices
            finally:
                nvml.nvmlShutdown()
