# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: LicenseRef-OpenMDW-1.1

"""Runtime capabilities shared by EgoHand and the standalone video reader.

EGOHAND_RUNTIME_PROFILE describes installed capabilities, rather than a per-video
preference. Container builds set it to release; source installs default to full.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class RuntimeProfile:
    name: str
    video_backend: str
    rendering: bool
    compilation: bool


_PROFILES = {
    "full": RuntimeProfile("full", "opencv", rendering=True, compilation=True),
    "release": RuntimeProfile("release", "ffmpeg", rendering=False, compilation=False),
}


def get_runtime_profile() -> RuntimeProfile:
    name = os.environ.get("EGOHAND_RUNTIME_PROFILE", "full")
    try:
        return _PROFILES[name]
    except KeyError as exc:
        raise ValueError(
            f"Unknown EGOHAND_RUNTIME_PROFILE={name!r}; choose full or release"
        ) from exc
