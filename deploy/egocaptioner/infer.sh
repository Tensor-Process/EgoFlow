#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
model_root="$project_root/models/egocaptioner"

export HF_HUB_OFFLINE=1
export HF_HOME="$model_root/cache/huggingface"
export TORCH_HOME="$model_root/cache/torch"
export TRITON_CACHE_DIR="$model_root/cache/triton"
export TORCHINDUCTOR_CACHE_DIR="$model_root/cache/torchinductor"
export CUDA_CACHE_PATH="$model_root/cache/cuda"

exec "$model_root/.venv/bin/python" "$model_root/upstream/infer.py" \
  --attn-implementation sdpa "$@" --model "$model_root/checkpoint"
