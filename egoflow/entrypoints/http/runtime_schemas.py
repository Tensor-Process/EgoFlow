"""Model registry, GPU telemetry and running-instance snapshots."""

from pydantic import ConfigDict, Field

from egoflow.core.contracts import Contract, Count, Positive


class ModelRegistration(Contract):
    model_id: str
    revision: str
    budget_bytes: Positive


class GpuStatus(Contract):
    uuid: str
    name: str
    index: Count | None
    utilization_percent: int | None = Field(ge=0, le=100)
    total_bytes: Count
    free_bytes: Count
    available_bytes: Count


class ModelInstance(Contract):
    id: str
    model_id: str
    revision: str
    state: str
    gpu_uuid: str
    pid: Positive | None
    budget_bytes: Positive
    used_bytes: Count | None
    active_leases: Count
    owners: list[str]
    inflight: Count
    error: str | None


class ModelStatus(Contract):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "server_instance_id": "00000000-0000-4000-8000-000000000001",
                    "sampled_at": "2026-12-15T00:00:00+00:00",
                    "telemetry_error": "GPU telemetry unavailable",
                    "models": [],
                    "gpus": [],
                    "instances": [],
                }
            ]
        }
    )

    server_instance_id: str
    sampled_at: str
    telemetry_error: str | None
    models: list[ModelRegistration]
    gpus: list[GpuStatus]
    instances: list[ModelInstance]
