#!/usr/bin/env bash
# 一键启动：后端 FastAPI(:8000) + 前端 Vite(:5173)，前端默认接真实后端。
# 用法：
#   ./start.sh            # 前端接后端（VITE_USE_MOCK=false）
#   ./start.sh --mock     # 前端仅用内置 Mock，仍会启动后端备用
#   ./start.sh --no-front # 只启动后端
#   ./start.sh --no-open  # 启动后不自动打开浏览器
# 启动后会等端口就绪并自动打开浏览器（前端 5173；--no-front 时打开后端 /docs）。
# Ctrl-C 一次即可同时停止前后端。
#
# 端口接管：若 :8000/:5173 上已有【本项目】的旧 uvicorn/vite 进程（例如上次
# 启动后忘了关，旧代码还在提供服务），脚本会自动停止它们再启动，保证一键启动
# 后跑的总是当前代码；若端口被非本项目进程占用则报错退出，不会误杀。

# 注意：不用 set -u —— macOS 自带 bash 3.2 对空数组/$@ 展开会误报 unbound variable。
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"

USE_MOCK="false"
START_FRONT="1"
OPEN_BROWSER="1"
for arg in "$@"; do
  case "$arg" in
    --mock) USE_MOCK="true" ;;
    --no-front) START_FRONT="0" ;;
    --no-open) OPEN_BROWSER="0" ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "未知参数: $arg" >&2; exit 1 ;;
  esac
done

# 等端口就绪后用系统默认浏览器打开（避免开到空白页）。在后台运行，不阻塞服务。
open_when_ready() {
  url="$1"; port="$2"
  i=0
  while [ "$i" -lt 60 ]; do
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
      exec 3>&- 3<&- 2>/dev/null || true
      break
    fi
    sleep 0.5
    i=$((i + 1))
  done
  if command -v open >/dev/null 2>&1; then
    echo "==> 打开浏览器 $url"; open "$url" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    echo "==> 打开浏览器 $url"; xdg-open "$url" >/dev/null 2>&1 || true
  else
    echo "==> 请在浏览器打开 $url"
  fi
}

# 接管端口：仅当占用进程能识别为本项目的 uvicorn/vite 时才停止它（先 TERM，
# 等不掉再 KILL）；其他进程一律报错退出，避免误杀无关服务。
takeover_port() {
  port="$1"; name="$2"
  pids="$(lsof -nP -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  [ -z "$pids" ] && return 0
  for pid in $pids; do
    cmd="$(ps -p "$pid" -o command= 2>/dev/null || true)"
    case "$cmd" in
      *"app.main:app"*|*"$ROOT"*)
        echo "==> 端口 :$port 已有旧的${name}进程 (PID $pid)，自动停止后以当前代码重启"
        kill "$pid" 2>/dev/null || true
        ;;
      "")
        ;; # 进程已自行退出
      *)
        echo "!! 端口 :$port 被非本项目进程占用 (PID $pid):" >&2
        echo "   $cmd" >&2
        echo "   请手动处理后重试（或换端口）。" >&2
        exit 1
        ;;
    esac
  done
  i=0
  while [ "$i" -lt 10 ]; do
    pids="$(lsof -nP -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
    [ -z "$pids" ] && return 0
    sleep 0.5
    i=$((i + 1))
  done
  for pid in $pids; do
    echo "==> PID $pid 未响应 TERM，强制停止"
    kill -9 "$pid" 2>/dev/null || true
  done
  sleep 0.5
}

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

takeover_port 8000 "后端"
echo "==> 启动后端 http://127.0.0.1:8000 （文档 /docs）"
# 仅绑定回环地址：后端持有论文原文与 API Key，单机使用无需暴露到局域网。
# 如确需局域网访问，自行改为 --host 0.0.0.0 并自担风险。
( cd "$BACKEND" && exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 ) &
PIDS+=("$!")

if [ "$START_FRONT" = "1" ]; then
  takeover_port 5173 "前端"
  echo "==> 准备前端依赖"
  ( cd "$FRONTEND" && [ -d node_modules ] || npm install )
  printf "VITE_USE_MOCK=%s\nVITE_API_TARGET=http://127.0.0.1:8000\n" "$USE_MOCK" > "$FRONTEND/.env"
  echo "==> 启动前端 http://127.0.0.1:5173 （USE_MOCK=$USE_MOCK）"
  ( cd "$FRONTEND" && exec npm run dev ) &
  PIDS+=("$!")
fi

if [ "$OPEN_BROWSER" = "1" ]; then
  if [ "$START_FRONT" = "1" ]; then
    open_when_ready "http://127.0.0.1:5173" 5173 &
  else
    open_when_ready "http://127.0.0.1:8000/docs" 8000 &
  fi
fi

echo "==> 已启动。Ctrl-C 停止全部。"
wait
