#!/usr/bin/env bash
# Run Compose with the local Ubuntu x86_64 single-GPU mounts.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

version=$(nvidia-smi --id=0 --query-gpu=driver_version --format=csv,noheader 2>/dev/null) || version=""
if [[ -z $version && -r /sys/module/nvidia/version ]]; then
    version=$(</sys/module/nvidia/version)
fi
if [[ ! $version =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
    echo "无法检测 NVIDIA 驱动版本，请在宿主机检查 nvidia-smi。" >&2
    exit 1
fi

library="/usr/lib/x86_64-linux-gnu/libnvidia-gpucomp.so.$version"
if [[ ! -f $library || ! -r $library ]]; then
    echo "无法读取 $library，请检查已加载的 NVIDIA 驱动与驱动库版本是否一致。" >&2
    exit 1
fi

# Pass the detected version through sudo without changing the project's .env.
export EGOFLOW_DRIVER_VERSION="$version"
prefix=()
if [[ ${1:-} == --sudo ]]; then
    prefix=(sudo --preserve-env=EGOFLOW_DRIVER_VERSION)
    shift
fi
if (( $# == 0 )); then
    set -- up --build --wait
fi
exec "${prefix[@]}" docker compose -f compose.yaml -f compose.direct.yaml "$@"
