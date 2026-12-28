#!/usr/bin/env bash
# An explicit "sh start.sh" bypasses the shebang.
if [ -z "${BASH_VERSION:-}" ]; then
    exec bash -- "$0" "$@"
fi
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-8765}"
PYTHON="$ROOT/.venv/bin/python"
RUN_DIR="$ROOT/.egoflow/run"
PID_FILE="$RUN_DIR/workbench.pid"
LOG_FILE="$ROOT/.egoflow/logs/workbench.log"

while (($#)); do
    case "$1" in
        --port)
            [[ $# -ge 2 ]] || { echo "用法：$0 [--port PORT]" >&2; exit 1; }
            PORT="$2"
            shift 2
            ;;
        -h|--help)
            echo "用法：$0 [--port PORT]，默认端口 8765，也可设置 PORT 环境变量。"
            exit 0
            ;;
        *) echo "未知参数：$1" >&2; exit 1 ;;
    esac
done

if [[ ! "$PORT" =~ ^[0-9]{1,5}$ ]] || ((10#$PORT > 65535)); then
    echo "端口必须是 0 到 65535 的整数。" >&2
    exit 1
fi
PORT=$((10#$PORT))

command -v flock >/dev/null || { echo "请先安装 flock（util-linux）。" >&2; exit 1; }
mkdir -p -- "$RUN_DIR" "$(dirname -- "$LOG_FILE")"
exec 9>"$RUN_DIR/workbench-control.lock"
flock -x 9

workbench_process_matches() {
    [[ "$pid" =~ ^[1-9][0-9]*$ && -n "$started" ]] || return 1
    [[ "$(TZ=UTC LC_ALL=C ps -p "$pid" -o lstart= 2>/dev/null)" == "$started" ]] || return 1
    [[ "$(ps -p "$pid" -o stat= 2>/dev/null)" != Z* ]]
}

if [[ -f "$PID_FILE" ]]; then
    pid="$(sed -n '1p' "$PID_FILE")"
    started="$(sed -n '2p' "$PID_FILE")"
    if workbench_process_matches; then
        echo "工作台已运行，PID $pid。日志位于 $LOG_FILE"
        exit 0
    fi
    rm -f -- "$PID_FILE"
fi

[[ -x "$PYTHON" ]] || {
    echo "缺少项目 Python 环境，请先执行 make sync EXTRAS='video trajectory web'。" >&2
    exit 1
}
command -v npm >/dev/null || { echo "请先安装 Node.js 和 npm。" >&2; exit 1; }
"$PYTHON" -c 'import fastapi, uvicorn, sqlalchemy'

cd -- "$ROOT"
if [[ ! -d apps/web/node_modules/bootstrap-icons ]]; then
    npm --prefix apps/web ci
fi
echo "正在构建前端…"
npm --prefix apps/web run build

echo "正在启动工作台…"
nohup "$PYTHON" -u "$ROOT/apps/main.py" --project-root "$ROOT" --port "$PORT" \
    </dev/null >"$LOG_FILE" 2>&1 9>&- &
pid=$!
started="$(TZ=UTC LC_ALL=C ps -p "$pid" -o lstart= 2>/dev/null || true)"
ready=false

workbench_cleanup_startup() {
    if [[ "$ready" != true ]]; then
        if workbench_process_matches; then
            kill -TERM "$pid" 2>/dev/null || true
            for ((cleanup_attempt = 0; cleanup_attempt < 300; cleanup_attempt++)); do
                workbench_process_matches || break
                sleep 0.2
            done
            if workbench_process_matches; then
                echo "工作台尚未退出，保留 PID 文件，可执行 stop.sh 重试。" >&2
                return
            fi
        fi
        wait "$pid" 2>/dev/null || true
        rm -f -- "$PID_FILE"
    fi
}
trap workbench_cleanup_startup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf '%s\n%s\n' "$pid" "$started" >"$PID_FILE"

for ((attempt = 0; attempt < 300; attempt++)); do
    if ! workbench_process_matches; then
        echo "工作台启动失败，日志如下。" >&2
        tail -n 30 -- "$LOG_FILE" >&2
        exit 1
    fi
    if url="$(sed -n 's/^EgoFlow: \(http:\/\/127\.0\.0\.1:[0-9]*\)$/\1/p' "$LOG_FILE")" && [[ -n "$url" ]]; then
        ready=true
        echo "工作台已启动，访问 $url"
        echo "PID $pid，日志位于 $LOG_FILE"
        exit 0
    fi
    sleep 0.2
done

echo "启动等待超过 60 秒，日志位于 $LOG_FILE。" >&2
tail -n 30 -- "$LOG_FILE" >&2
exit 1
