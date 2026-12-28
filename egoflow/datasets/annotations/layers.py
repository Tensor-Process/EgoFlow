"""Frame-layer policy shared by physical clips, logical actions and training packages."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, kw_only=True)
class FrameLayers:
    hands: str | None
    sensors: str | None


def resolve_layers(
    *,
    selected_clip: str | None,
    selected_native: str | None,
    selected_model: str | None,
    native: str | None,
    adopted_clip: str | None,
    logical: bool,
    pinned_sensors: str | None,
) -> FrameLayers:
    """Geometry follows the selected revision. Sensor observations follow the source.

    A logical action freezes its binding, including an explicitly missing observation.
    The caller must supply only clip assets adopted by the pinned snapshot's ancestry.
    """
    return FrameLayers(
        hands=selected_clip or selected_native or selected_model,
        sensors=pinned_sensors if logical else native or selected_clip or adopted_clip,
    )


@dataclass(frozen=True)
class LayerSpec:
    group: Literal["hands", "sensors", "calibration"]
    alignment: Literal["static", "frame"]


# Unknown model output arrays are per-frame hand geometry. Other layers opt in here.
HAND_FRAME = LayerSpec("hands", "frame")
LAYERS = {
    "confidence_names": LayerSpec("sensors", "static"),
    "egodex_source_sha256": LayerSpec("sensors", "static"),
    "confidences": LayerSpec("sensors", "frame"),
    "world_from_camera": LayerSpec("sensors", "frame"),
    "hand_names": LayerSpec("hands", "static"),
    "intrinsic": LayerSpec("calibration", "static"),
    "camera_from_joint": HAND_FRAME,
    "valid": HAND_FRAME,
}
STATIC = frozenset(k for k, spec in LAYERS.items() if spec.alignment == "static")
SENSORS = frozenset(k for k, spec in LAYERS.items() if spec.group == "sensors")
