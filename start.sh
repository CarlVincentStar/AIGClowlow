#!/usr/bin/env bash
# 一键启动：后端 FastAPI(:8000) + 前端 Vite(:5173)，前端默认接真实后端。
# 用法：
#   ./start.sh            # 前端接后端（VITE_USE_MOCK=false）
#   ./start.sh --mock     # 前端仅用内置 Mock，仍会启动后端备用
#   ./start.sh --no-front # 只启动后端
# Ctrl-C 一次即可同时停止前后端。

# 注意：不用 set -u —— macOS 自带 bash 3.2 对空数组/$@ 展开会误报 unbound variable。
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"

USE_MOCK="false"
START_FRONT="1"
for arg in "$@"; do
  case "$arg" in
    --mock) USE_MOCK="true" ;;
    --no-front) START_FRONT="0" ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "未知参数: $arg" >&2; exit 1 ;;
  esac
done

# 选 Python：优先 3.11，其次 python3。
PY="python3"
for cand in /Users/qianfufu/.local/bin/python3.11 python3.11; do
  if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done

echo "==> 准备后端虚拟环境"
if [ ! -x "$BACKEND/.venv/bin/python" ]; then
  "$PY" -m venv "$BACKEND/.venv"
  "$BACKEND/.venv/bin/python" -m pip install -q --upgrade pip
  "$BACKEND/.venv/bin/python" -m pip install -q -r "$BACKEND/requirements.txt"
fi
[ -f "$BACKEND/.env" ] || cp "$BACKEND/.env.example" "$BACKEND/.env"

# 退出时清理后台进程。
PIDS=()
cleanup() { echo; echo "==> 停止服务"; for p in "${PIDS[@]:-}"; do kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT INT TERM

echo "==> 启动后端 http://localhost:8000 （文档 /docs）"
( cd "$BACKEND" && exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 ) &
PIDS+=("$!")

if [ "$START_FRONT" = "1" ]; then
  echo "==> 准备前端依赖"
  ( cd "$FRONTEND" && [ -d node_modules ] || npm install )
  printf "VITE_USE_MOCK=%s\nVITE_API_TARGET=http://localhost:8000\n" "$USE_MOCK" > "$FRONTEND/.env"
  echo "==> 启动前端 http://localhost:5173 （USE_MOCK=$USE_MOCK）"
  ( cd "$FRONTEND" && exec npm run dev ) &
  PIDS+=("$!")
fi

echo "==> 已启动。Ctrl-C 停止全部。"
wait
