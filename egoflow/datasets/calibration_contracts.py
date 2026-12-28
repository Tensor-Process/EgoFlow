"""Versioned camera intrinsics; validation does not establish capture accuracy."""

from typing import Literal, Self

from pydantic import Field, model_validator

from egoflow.core.contracts import Contract, NonEmpty, Positive, content_digest


class CameraMatrix(Contract):
    matrix_3x3: tuple[tuple[float, float, float], ...] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def pinhole_matrix(self) -> Self:
        k = self.matrix_3x3
        if k[0][0] <= 0 or k[1][1] <= 0 or k[2] != (0, 0, 1):
            raise ValueError("positive focal lengths and homogeneous last row required")
        if k[0][1] != 0 or k[1][0] != 0:
            raise ValueError("skewed camera matrices are not supported")
        return self


class CameraIntrinsics(Contract):
    model: Literal["PINHOLE", "KB4", "FISHEYE624", "RATIONAL_POLYNOMIAL"]
    image_width: Positive
    image_height: Positive
    camera_matrix: CameraMatrix
    # Required: missing distortion information must not become an assertion of no distortion.
    distortion_coefficients: tuple[float, ...]

    @model_validator(mode="after")
    def distortion_count(self) -> Self:
        counts = {"PINHOLE": 0, "KB4": 4, "FISHEYE624": 12, "RATIONAL_POLYNOMIAL": 14}
        if len(self.distortion_coefficients) != counts[self.model]:
            raise ValueError("distortion coefficient count does not match camera model")
        return self

    @property
    def fingerprint(self) -> str:
        return content_digest(self.model_dump(mode="json"))


class CalibrationRegistration(Contract):
    intrinsics: CameraIntrinsics
    source_kind: Literal["source", "user", "derived"] = "user"
    verification_state: Literal["declared", "verified", "estimated"] = "declared"
    evidence: NonEmpty


class CalibrationBindingRequest(Contract):
    video_stream_id: NonEmpty
    calibration_id: NonEmpty
    evidence: NonEmpty
    supersedes_id: NonEmpty | None = None
