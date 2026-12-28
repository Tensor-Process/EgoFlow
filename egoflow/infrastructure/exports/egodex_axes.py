"""SOMA camera transforms to the empirically calibrated EgoDex hand frames."""

from typing import Any

from egoflow.operators.soma import valid_rotations

AXIS_MAPPING = "soma25-egodex/1"
# C = R_soma.T @ R_reference. Robust SO(3) means for the wrists, median
# twists about the longitudinal X axis for the 19 non-terminal finger bones.
_BONES = tuple(i for i in range(1, 25) if i % 5 != 4)
# fmt: off
_WRIST = (
    (
        0.9937489877, -0.0599719478, 0.0941611116,
        0.1096062144, 0.3639604914, -0.9249428299,
        0.0211996986, 0.9294816438, 0.368258668,
    ),
    (
        0.9974140006, -0.07182446, -0.002560919,
        0.0253583959, 0.3850414893, -0.9225508134,
        0.0672477741, 0.9201001568, 0.3858671253,
    ),
)
_TWIST_DEG = (
    (
        101.722287, 107.496193, 119.341804, 71.656303, 75.69548,
        80.781614, 79.405988, 71.698235, 71.372686, 74.564084,
        79.960061, 75.68372, 86.285767, 80.640577, 75.198845,
        78.038889, 77.313846, 76.311389, 82.625708,
    ),
    (
        91.093212, 94.086572, 103.91692, 67.785124, 69.548803,
        77.008612, 75.9118, 70.028765, 68.39555, 72.024539,
        78.502598, 74.582394, 83.700138, 83.203257, 79.303299,
        80.636175, 81.180708, 79.027348, 83.378562,
    ),
)
# fmt: on


def _basis() -> Any:
    import numpy as np

    angle = np.deg2rad(_TWIST_DEG)
    c, s = np.cos(angle), np.sin(angle)
    basis = np.broadcast_to(np.eye(3), (2, 25, 3, 3)).copy()
    basis[:, 0] = np.asarray(_WRIST).reshape(2, 3, 3)
    basis[:, _BONES, 1, 1] = basis[:, _BONES, 2, 2] = c
    basis[:, _BONES, 1, 2] = -s
    basis[:, _BONES, 2, 1] = s
    return basis


def _rigid(matrix: Any) -> bool:
    import numpy as np

    return bool(
        np.isfinite(matrix).all()
        and np.allclose(matrix[..., 3, :], (0, 0, 0, 1), atol=1e-7)
        and valid_rotations(matrix[..., :3, :3]).all()
    )


def world_hands(camera: Any, soma: Any) -> Any:
    """Right-multiply local axes only. Never rotate or rescale joint centers."""
    import numpy as np

    if camera.shape != (len(soma), 4, 4) or not _rigid(camera):
        raise ValueError("EgoDex 需要逐帧有效的世界相机位姿")
    if soma.shape[1:] != (2, 25, 4, 4) or not _rigid(soma):
        raise ValueError("EgoHand 关节变换不是有效刚体变换")
    local = soma.astype(np.float64)
    rotation = local[..., :3, :3]
    rotation[:] = rotation @ _basis()
    # EgoDex fingertips share the distal phalanx orientation but have their own center.
    rotation[:, :, 4::5] = rotation[:, :, 3::5]
    xyz = local[..., :3, 3]
    bone = xyz[:, :, np.add(_BONES, 1)] - xyz[:, :, _BONES]
    length = np.linalg.norm(bone, axis=-1)
    direction = rotation[:, :, _BONES][..., :, 0]
    signed = (direction * bone).sum(axis=-1) * np.asarray([1, -1])[None, :, None]
    if (
        np.any(xyz[..., 2] <= 0)
        or np.any(length < 1e-6)
        or np.any(signed < length * np.cos(np.deg2rad(1)))
    ):
        raise ValueError("EgoHand 关节坐标与旋转轴不一致，请检查手别和骨骼顺序")
    return camera[:, None, None] @ local
