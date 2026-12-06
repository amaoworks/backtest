# 回测工作台

## 简介

面向 1–5 位用户的独立部署回测工具，支持导入 CSV 或通过项目自带的独立富途 OpenD 拉取美股 / ETF 历史行情运行策略回测。

- 引擎选型说明：[ADR 0001](docs/adr/0001-engine-choice.md)
- 数据恢复步骤：[恢复演练](docs/restore-data.md)
- CI 检查流程：[ci.yml](.github/workflows/ci.yml)

## 快速启动

本地开发需要 Bash、uv、Node 和 pnpm。Python 与 Node 版本见 `.python-version` 和 `.nvmrc`。

```sh
./dev.sh
./dev.sh --help
./dev.sh --skip-install --port 4180 --api-port 8001
```

默认在 `127.0.0.1:4173` 启动工作台、在 `127.0.0.1:8000` 启动 API，同时启动 worker。没有配置 `OIDC_ISSUER` 时，使用模拟 YPASS，调试数据会在 Ctrl+C 停止后清理。登录后可导入示例 CSV 回测：[示例 CSV](frontend/public/sample-daily.csv)。

### 用真实 YPASS 调试

在根目录 `.env` 填好 `OIDC_ISSUER`、客户端配置和会话密钥，再运行 `./dev.sh`。通过该客户端完成 YPASS 登录的账号即可使用工作台。也可以用 `./dev.sh --env-file .env.local` 指定其他配置文件。真实登录模式默认将数据保存在 `./data.local`，可用 `DATA_DIR` 指定路径。

通过 Nginx 访问时，将上游指向 `127.0.0.1:4173` 并传递访问域名的 `Host`。将 `PUBLIC_URL` 设为浏览器使用的 HTTPS 地址，例如 `https://bt.example.com`。Vite 会放行该域名，YPASS 客户端回调填写 `https://bt.example.com/api/auth/callback`。

### 开发检查

开发模式的 API 文档位于 `/api/docs`。修改接口后重新生成 TypeScript 声明。

```sh
uv run --locked --project backend pre-commit install
pnpm --dir frontend openapi:generate
node scripts/extract-prototype-golden.mjs --check
uv run --locked --project backend pytest backend/tests
pnpm --dir frontend test
pnpm --dir frontend test:e2e
```

默认回测引擎为 NautilusTrader，可设置 `ENGINE=reference` 使用参考引擎。运行 `node scripts/extract-prototype-golden.mjs` 可从原型重新生成对照数据。提交使用 Conventional Commits（例如 `fix: 修复行情缓存`），发版标签遵循 SemVer（例如 `v1.2.3`）。

## 配置说明

```sh
cp -n .env.example .env
chmod 600 .env
```

- 配置优先级为内置默认值 → 配置文件 → 进程环境变量 → 对应的命令行参数。Compose 默认读取根目录 `.env`，可使用 `docker compose --env-file .env.local` 或 `./dev.sh docker --env-file=.env.local` 加载其他文件。
- 启用 YPASS 时，在 `.env` 填写 `OIDC_ISSUER`、注册的 `OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET` 和至少 32 字节的随机 `SESSION_SECRET`（可用 `openssl rand -hex 32` 生成）。API 启动时检查登录配置；留空 `OIDC_ISSUER` 时仅可用于健康检查。
- `PUBLIC_URL` 使用浏览器实际访问的站点地址。Compose 通过 `WEB_PORT` 设置监听端口，本地调试用 `./dev.sh --port`。访问地址变更后，同步更新 `PUBLIC_URL` 以及 YPASS 登记的回调地址（`PUBLIC_URL` 加 `/api/auth/callback`）。

完整变量见 [环境变量示例](.env.example)。

## 部署方式

### 本地构建镜像（仅 CSV 模式）

默认只启动一个 `app` 容器，内含 Web、API 和 worker，绑定宿主机 `127.0.0.1:8080`。数据保存在当前目录 `./data` 中。健康接口返回数据库、worker 和 OpenD 的状态。

```sh
./dev.sh docker
curl --fail http://127.0.0.1:8080/api/health
./dev.sh down
```

也可用 `./dev.sh build` 只构建镜像。Caddy 配置随应用镜像打包，修改后通过重新构建生效。

从原先的三容器部署升级时，先用 `docker compose down --remove-orphans` 停掉旧容器；若原先数据在命名卷 `backtest-data` 中，可迁移到当前目录 `./data` 后再启动。

### 一键启动含独立富途 OpenD 的完整部署

本仓库在 [`futu-opend/`](futu-opend/Dockerfile) 内置了独立的富途 OpenD 容器构建与启动脚本，不依赖任何外部项目。

1. 在 `.env` 中配置富途账号与密码 MD5（32 位小写，可用 `printf '%s' '你的密码' | md5sum` 生成）：

```sh
FUTU_ACCOUNT_ID=你的牛牛号
FUTU_ACCOUNT_PWD_MD5=32位MD5
```

2. 启动应用容器和可选的 `opend` 容器。

```sh
./dev.sh docker --with-opend
# 或直接使用 docker compose：
docker compose --profile opend up -d --build --wait
```

- 首次启动会自动下载并缓存 `FutuOpenD`（默认 `10.9.6908`）到 `opend-bin` 卷，登录设备状态持久化在 `opend-data` 卷中，重启不会重复下载或丢失设备信任。
- 行情端口默认仅在 Docker 内部网络及宿主机 `127.0.0.1:11111` 可达，设备验证端口默认绑定宿主机 `127.0.0.1:22222`。
- 首次登录或更换设备需要验证码时，查看 `docker compose --profile opend logs -f opend` 并通过 `telnet 127.0.0.1 22222` 完成验证。
- 待 `/api/health` 中 `opend.status` 为 `ok` 后，即可在工作台选择「富途」提交已收盘区间的回测。
- 本地 `./dev.sh` 调试时，也可以单独运行 `./dev.sh opend` 拉起自带 OpenD 容器（后端裸机默认连 `127.0.0.1:11111`）。

### 使用 GHCR 镜像

推送 `v1.2.3` 这类 Git 标签后，GitHub Actions 会构建并发布 `ghcr.io/amaoworks/backtest:v1.2.3` 与 `ghcr.io/amaoworks/backtest-opend:v1.2.3`。从分支手动运行会发布 `sha-<完整提交哈希>` 标签。私有镜像需要先在部署主机登录 GHCR。[发布工作流](.github/workflows/release.yml)

在部署主机放好 `docker-compose.yml` 和 `.env`。在 `.env` 中将 `APP_IMAGE`（以及按需 `OPEND_IMAGE`）设为已发布的镜像标签，例如 `ghcr.io/amaoworks/backtest:v1.2.3`。

```sh
docker compose pull app
docker compose up -d --no-build --wait app

# 如需同时运行富途 OpenD：
docker compose --profile opend pull
docker compose --profile opend up -d --no-build --wait
```

### 裸机运行

安装 Caddy，按配置说明填写 `.env`。从项目根目录安装依赖、构建前端，再分别在三个终端启动 API、worker 和 Caddy。先启动 API 初始化数据库，API 及 worker 需使用同一数据目录（可在 `.env` 设置 `DATA_DIR=./data.local`）。

```sh
uv sync --locked --project backend
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend build

# 终端 1
uv run --no-sync --project backend --env-file .env uvicorn backtest.api.main:app --host 127.0.0.1 --port 8000

# 终端 2
uv run --no-sync --project backend --env-file .env python -m backtest.jobs.worker

# 终端 3
BACKTEST_WEB_HOST=127.0.0.1 BACKTEST_API_UPSTREAM=127.0.0.1:8000 BACKTEST_WEB_ROOT="$PWD/frontend/dist" \
  uv run --no-project --env-file .env caddy run --config deploy/Caddyfile
```
