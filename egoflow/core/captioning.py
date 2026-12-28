"""Versioned caption worker contracts; validation has no I/O or model imports."""

from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from egoflow.core.contracts import Contract, NonEmpty, Sha256, content_digest

CaptionTask = Literal["full", "overview", "segments"]
CaptionLanguage = Literal["en", "zh-CN"]


class CaptionSampling(Contract):
    target_fps: float = Field(default=4.0, gt=0, le=30)
    max_frames: int = Field(default=32, strict=True, ge=4, le=256)

    @field_validator("max_frames")
    @classmethod
    def even_frames(cls, value: int) -> int:
        if value % 2:
            raise ValueError("max_frames must be even")
        return value


class CaptionGeneration(Contract):
    max_new_tokens: int = Field(default=2048, strict=True, ge=1, le=16384)
    temperature: float = Field(default=0.0, strict=True, ge=0, le=0)
    seed: int = Field(default=42, strict=True, ge=0, le=2**32 - 1)


class CaptionWindowParameters(Contract):
    schema_version: Literal["egocaptioner.input/1"] = "egocaptioner.input/1"
    task_id: NonEmpty
    run_id: NonEmpty
    video_path: Path
    video_sha256: Sha256
    video_size_bytes: int = Field(strict=True, gt=0)
    range_start_us: int = Field(strict=True, ge=0)
    range_end_us: int = Field(strict=True, gt=0)
    language: CaptionLanguage = "en"
    sampling: CaptionSampling = CaptionSampling()
    generation: CaptionGeneration = CaptionGeneration()

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not self.video_path.is_absolute():
            raise ValueError("absolute video_path required")
        if self.range_end_us <= self.range_start_us:
            raise ValueError("end must be after start")
        return self


class CaptionRequest(CaptionWindowParameters):
    task: CaptionTask = "full"

    @property
    def content_identity(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"video_path", "task_id", "run_id"})

    def generation_key(self, profile_sha256: str) -> str:
        return content_digest({"input": self.content_identity, "profile": profile_sha256})


class CaptionArtifact(Contract):
    path: str
    sha256: Sha256
    size_bytes: int = Field(strict=True, ge=0)

    @field_validator("path")
    @classmethod
    def relative_file(cls, value: str) -> str:
        p = Path(value)
        if not value or p.is_absolute() or len(p.parts) != 1 or value in (".", ".."):
            raise ValueError("artifact must be a single relative filename")
        return value


class CaptionLimits(Contract):
    max_frames: int = Field(default=32, strict=True, ge=4, le=256)
    max_fps: float = Field(default=4.0, gt=0, le=30)
    max_new_tokens: int = Field(default=2048, strict=True, ge=1, le=16384)
    max_input_tokens: int = Field(default=8192, strict=True, ge=512, le=65536)
    max_pixels: int = Field(default=150528, strict=True, ge=65536, le=1048576)
    max_decode_pixels: int = Field(default=16777216, strict=True, ge=65536)
    max_source_frames: int = Field(default=100000, strict=True, ge=4, le=1000000)
    max_video_bytes: int = Field(default=32 * 1024**3, strict=True, gt=0)
    max_result_bytes: int = Field(default=2 * 1024**2, strict=True, gt=0, le=16 * 1024**2)

    @field_validator("max_frames")
    @classmethod
    def even_frames(cls, value: int) -> int:
        return CaptionSampling.even_frames(value)


class CaptionWorkerConfig(Contract):
    checkpoint: Path
    asset_manifest: Path
    asset_manifest_sha256: Sha256
    worker_source_sha256: Sha256
    cache_directory: Path
    model_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    upstream_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    adapter_version: Literal["egocaptioner/1"] = "egocaptioner/1"
    limits: CaptionLimits = CaptionLimits()

    @property
    def identity(self) -> dict[str, Any]:
        return self.model_dump(
            mode="json", exclude={"checkpoint", "asset_manifest", "cache_directory"}
        ) | {
            "runtime": {
                "torch": "2.10.0",
                "torchvision": "0.25.0",
                "transformers": "5.5.3",
                "av": "18.1.1",
                "qwen-vl-utils": "0.0.14",
                "accelerate": "1.14.0",
                "torchcodec": "0.10.0",
                "triton": "3.6.0",
                "fla-core": "0.6.0",
                "tilelang": "0.1.15",
                "numpy": "2.5.5",
                "dtype": "bfloat16",
                "attention": "sdpa",
                "linear_attention": "torch",
            }
        }

    @property
    def profile_sha256(self) -> str:
        return content_digest(self.identity)

    @property
    def revision(self) -> str:
        return "egocaptioner-" + self.profile_sha256[:24]


class CaptionManifest(Contract):
    schema_version: Literal["egocaptioner.result/1"] = "egocaptioner.result/1"
    request_id: NonEmpty
    request_sha256: Sha256
    generation_key: Sha256
    model_revision: NonEmpty
    profile_sha256: Sha256
    video_sha256: Sha256
    range_start_us: int = Field(strict=True, ge=0)
    range_end_us: int = Field(strict=True, gt=0)
    task: CaptionTask
    generation_status: Literal["complete", "truncated", "empty"]
    finish_reason: Literal["eos", "length", "empty"]
    artifacts: dict[str, CaptionArtifact]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.range_end_us <= self.range_start_us:
            raise ValueError("invalid result range")
        if set(self.artifacts) != {"raw", "evidence", "metrics"}:
            raise ValueError("raw, evidence and metrics are required")
        if len({a.path for a in self.artifacts.values()}) != 3:
            raise ValueError("artifact paths must be distinct")
        expected = {"complete": "eos", "truncated": "length", "empty": "empty"}
        if expected[self.generation_status] != self.finish_reason:
            raise ValueError("generation status does not match finish reason")
        return self


class CaptionSegment(Contract):
    position: int = Field(strict=True, ge=0)
    source_start_us: int = Field(strict=True, ge=0)
    source_end_us: int = Field(strict=True, gt=0)
    local_start_us: int = Field(strict=True, ge=0)
    local_end_us: int = Field(strict=True, gt=0)
    description: NonEmpty
    raw_start: int = Field(strict=True, ge=0)
    raw_end: int = Field(strict=True, gt=0)

    @model_validator(mode="after")
    def valid_interval(self) -> Self:
        if (
            self.local_end_us <= self.local_start_us
            or self.source_end_us <= self.source_start_us
            or self.raw_end <= self.raw_start
            or self.source_end_us - self.source_start_us != self.local_end_us - self.local_start_us
        ):
            raise ValueError("invalid segment interval or source time translation")
        return self


class CaptionNormalization(Contract):
    parser_version: str = "egocaptioner.parser/1"
    language: CaptionLanguage = "en"
    time_axis: Literal["video_first_valid_pts"] = "video_first_valid_pts"
    overview: str | None
    segments: tuple[CaptionSegment, ...]
    issues: tuple[str, ...] = ()
    raw_sha256: Sha256
    normalization_key: Sha256
