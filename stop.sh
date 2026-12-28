#!/usr/bin/env bash
# An explicit "sh stop.sh" bypasses the shebang.
if [ -z "${BASH_VERSION:-}" ]; then
    exec bash -- "$0" "$@"
fi
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUN_DIR="$ROOT/.egoflow/run"
PID_FILE="$RUN_DIR/workbench.pid"

if (($#)); then
    if [[ $# == 1 && ( "$1" == "--help" || "$1" == "-h" ) ]]; then
        echo "用法：$0，正常关闭由 start.sh 启动的工作台及其 Worker。"
        exit 0
    fi
    echo "用法：$0" >&2
    exit 1
fi

command -v flock >/dev/null || { echo "请先安装 flock（util-linux）。" >&2; exit 1; }
mkdir -p -- "$RUN_DIR"
exec 9>"$RUN_DIR/workbench-control.lock"
flock -x 9

if [[ ! -f "$PID_FILE" ]]; then
    echo "没有由 start.sh 管理的工作台进程。"
    exit 0
fi

pid="$(sed -n '1p' "$PID_FILE")"
started="$(sed -n '2p' "$PID_FILE")"

workbench_process_matches() {
    [[ "$pid" =~ ^[1-9][0-9]*$ && -n "$started" ]] || return 1
    [[ "$(TZ=UTC LC_ALL=C ps -p "$pid" -o lstart= 2>/dev/null)" == "$started" ]] || return 1
    [[ "$(ps -p "$pid" -o stat= 2>/dev/null)" != Z* ]]
}

if ! workbench_process_matches; then
    rm -f -- "$PID_FILE"
    echo "工作台已停止，已清理过期的 PID 文件。"
    exit 0
fi

echo "正在停止工作台，PID $pid…"
kill -TERM "$pid" 2>/dev/null || true
for ((attempt = 0; attempt < 300; attempt++)); do
    if ! workbench_process_matches; then
        rm -f -- "$PID_FILE"
        echo "工作台已停止。"
        exit 0
    fi
    sleep 0.2
done

echo "工作台在 60 秒内未退出，保留 PID 文件。请查看 $ROOT/.egoflow/logs/workbench.log。" >&2
exit 1
