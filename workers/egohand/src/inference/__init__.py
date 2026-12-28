# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: LicenseRef-OpenMDW-1.1

"""Vendored EgoHand runtime used by egoflow_egohand_worker.

The worker owns video orchestration and calls pipeline.predictor directly.
The original CLI, pipeline wrapper, YAML builders and renderers are omitted.
"""
