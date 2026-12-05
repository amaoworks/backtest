#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
用法
  ./dev.sh [local] [--port PORT] [--api-port PORT] [--skip-install]
                                        启动本地调试，默认检查并安装依赖
  ./dev.sh docker [--env-file FILE]      构建镜像并启动 Docker Compose
  ./dev.sh build  [--env-file FILE]      只构建 Docker 镜像
  ./dev.sh down   [--env-file FILE]      停止 Docker Compose，保留数据卷
  ./dev.sh --help                        查看帮助

本地端口默认 4173 / 8000，可用 BACKTEST_DEV_WEB_PORT /
BACKTEST_DEV_API_PORT 设置。命令行参数优先，也支持 --port=4180。
Docker 默认读取根目录 .env，也可以用 --env-file 指定其他文件。
Docker 工作台默认使用 8080，可在 .env 中修改 WEB_PORT 和 PUBLIC_URL。
EOF
}

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" > /dev/null || fail "找不到 $1，请先安装。"
}

parse_port() {
  local name=$1 value=$2
  if [[ ! $value =~ ^[0-9]{1,5}$ ]] || (( 10#$value < 1 || 10#$value > 65535 )); then
    fail "$name 需要 1 到 65535 之间的端口号。"
  fi
  printf '%d\n' "$((10#$value))"
}

stop_local() {
  local pid
  for pid in "$api_pid" "$web_pid"; do
    if [[ -n "$pid" ]]; then
      kill -TERM -- "-$pid" 2>/dev/null || true
    fi
  done
  wait || true
}

mode=${1:-local}
case "$mode" in
  --port|--port=*|--api-port|--api-port=*|--skip-install) mode=local ;;
  *) if (( $# )); then shift; fi ;;
esac
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

case "$mode" in
  -h|--help|help)
    usage
    ;;
  local)
    install=true
    web_port=${BACKTEST_DEV_WEB_PORT:-4173}
    api_port=${BACKTEST_DEV_API_PORT:-8000}
    while (( $# )); do
      case "$1" in
        --skip-install)
          install=false
          shift
          ;;
        --port|--port=*|--api-port|--api-port=*)
          option=${1%%=*}
          if [[ $1 == *=* ]]; then
            value=${1#*=}
            shift
          else
            value=${2:-}
            [[ -n "$value" ]] || fail "$option 需要端口号。"
            shift 2
          fi
          if [[ $option == --port ]]; then
            web_port=$value
          else
            api_port=$value
          fi
          ;;
        -h|--help)
          usage
          exit 0
          ;;
        *)
          fail "未知本地参数，运行 ./dev.sh --help 查看用法。"
          ;;
      esac
    done
    web_port=$(parse_port --port "$web_port")
    api_port=$(parse_port --api-port "$api_port")
    [[ $web_port != "$api_port" ]] || fail "工作台和 API 需要使用不同的端口。"
    require_command uv
    require_command pnpm
    cd -- "$root"
    if "$install"; then
      uv sync --locked --project backend
      if [[ ! -x frontend/node_modules/.bin/vite ]] ||
        ! cmp -s frontend/pnpm-lock.yaml frontend/node_modules/.pnpm/lock.yaml; then
        pnpm --dir frontend install --frozen-lockfile --config.confirm-modules-purge=false
      fi
    fi

    # Give each server its own process group so shutdown also reaches its children.
    set -m
    api_pid=
    web_pid=
    trap stop_local EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    BACKTEST_DEV_WEB_PORT="$web_port" BACKTEST_DEV_API_PORT="$api_port" \
      uv run --no-sync --project backend python backend/tests/e2e_stack.py &
    api_pid=$!
    BACKTEST_DEV_API_PORT="$api_port" \
      pnpm --dir frontend dev --host 127.0.0.1 --port "$web_port" --strictPort &
    web_pid=$!
    printf '正在启动工作台 http://127.0.0.1:%s 和 API http://127.0.0.1:%s，按 Ctrl+C 停止。\n' \
      "$web_port" "$api_port"

    while kill -0 "$api_pid" 2>/dev/null && kill -0 "$web_pid" 2>/dev/null; do
      sleep 1
    done
    if kill -0 "$api_pid" 2>/dev/null; then
      exited_pid=$web_pid
      server=Vite
    else
      exited_pid=$api_pid
      server=API
    fi
    status=0
    wait "$exited_pid" || status=$?
    printf '%s 已退出（%s），正在停止其余服务。\n' "$server" "$status" >&2
    exit "$((status == 0 ? 1 : status))"
    ;;
  docker|build|down)
    env_file=
    case "${1:-}" in
      --env-file)
        [[ -n ${2:-} ]] || fail "--env-file 需要文件路径。"
        env_file=$2
        shift 2
        ;;
      --env-file=*)
        env_file=${1#*=}
        [[ -n "$env_file" ]] || fail "--env-file 需要文件路径。"
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
    esac
    (( $# == 0 )) || fail "未知 Docker 参数，运行 ./dev.sh --help 查看用法。"
    if [[ -n "$env_file" ]]; then
      [[ $env_file = /* ]] || env_file="$PWD/$env_file"
      [[ -f "$env_file" && -r "$env_file" ]] || fail "无法读取 $env_file"
    elif [[ ! -f "$root/.env" && -z ${COMPOSE_ENV_FILES:-} &&
            ${COMPOSE_DISABLE_ENV_FILE:-} != 1 && -f "$root/deploy/.env" ]]; then
      env_file="$root/deploy/.env"
    fi
    require_command docker
    cd -- "$root"
    compose=(docker compose -f docker-compose.yml)
    if [[ -n "$env_file" ]]; then
      compose+=(--env-file "$env_file")
    fi
    case "$mode" in
      docker) exec "${compose[@]}" up --build -d --wait ;;
      build) exec "${compose[@]}" build api worker web ;;
      down) exec "${compose[@]}" down ;;
    esac
    ;;
  *)
    fail "未知命令，运行 ./dev.sh --help 查看用法。"
    ;;
esac
