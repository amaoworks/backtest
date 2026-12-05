# 回测工作台

## 简介

面向 1–5 位用户的独立部署回测工具，支持导入 CSV 或使用富途行情运行策略回测。开发范围见 [MVP 计划](MVP-PLAN.md) 和 [实施规格](SPEC.md)。

## 快速启动

本地开发需要 Bash、uv、Node 和 pnpm。Python 与 Node 版本见 `.python-version` 和 `.nvmrc`。

```sh
./dev.sh
./dev.sh --help
./dev.sh --skip-install --port 4180 --api-port 8001
```

默认在 `127.0.0.1:4173` 启动工作台、在 `127.0.0.1:8000` 启动 API，同时启动 worker。没有配置 `OIDC_ISSUER` 时，使用模拟 YPASS，调试数据会在 Ctrl+C 停止后清理。登录后可导入示例 CSV 回测。 [示例 CSV](frontend/public/sample-daily.csv)

### 用真实 YPASS 调试

在根目录 `.env` 填好 `OIDC_ISSUER`、客户端配置和会话密钥，再运行 `./dev.sh`。通过该客户端完成 YPASS 登录的账号即可使用工作台。也可以用 `./dev.sh --env-file .env.local` 指定其他配置文件。真实登录模式默认将数据保存在 `./data.local`，可用 `DATA_DIR` 指定路径。

通过 Nginx 访问时，将上游指向 `127.0.0.1:4173` 并传递访问域名的 `Host`。将 `PUBLIC_URL` 设为浏览器使用的 HTTPS 地址，例如 `https://bt.vm2.de5.net`。Vite 会放行该域名，YPASS 客户端回调填写 `https://bt.vm2.de5.net/api/auth/callback`。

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

默认回测引擎为 NautilusTrader，可设置 `ENGINE=reference` 使用参考引擎。运行 `node scripts/extract-prototype-golden.mjs` 可从原型重新生成对照数据。提交使用 Conventional Commits（例如 `fix: 修复行情缓存`），发版标签遵循 SemVer（例如 `v1.2.3`）。 [引擎选型](docs/adr/0001-engine-choice.md) · [CI 检查](.github/workflows/ci.yml)

## 配置说明

```sh
cp -n .env.example .env
chmod 600 .env
```

- 配置优先级为内置默认值 → 配置文件 → 进程环境变量 → 对应的命令行参数。Compose 默认读取根目录 `.env`，可使用 `docker compose --env-file .env.local` 或 `./dev.sh docker --env-file=.env.local` 加载其他文件。
- 启用 YPASS 时，在 `.env` 填写 `OIDC_ISSUER`、注册的 `OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET` 和至少 32 字节的随机 `SESSION_SECRET`（可用 `openssl rand -hex 32` 生成）。API 启动时检查登录配置。部署时留空 `OIDC_ISSUER` 可启动服务供健康检查。
- `PUBLIC_URL` 使用浏览器实际访问的站点地址。Compose 通过 `WEB_PORT` 设置监听端口，本地调试用 `./dev.sh --port`。访问地址变更后，同步更新 `PUBLIC_URL` 以及 YPASS 登记的回调地址（`PUBLIC_URL` 加 `/api/auth/callback`）。
- 从旧部署升级时，将已有的 `deploy/.env` 移到根目录。默认 Compose 项目名仍为 `deploy`，可继续使用原有数据卷。若旧部署指定了项目名，请沿用同一个 `-p` 或 `COMPOSE_PROJECT_NAME`。已有备份任务需将脚本路径更新为 `scripts/backup-data.sh`。

[环境变量示例](.env.example)

## 部署方式

### 本地构建镜像

默认绑定宿主机 `127.0.0.1:8080`。健康接口返回数据库、worker 和 OpenD 的状态。

```sh
docker compose up -d --build --wait
curl --fail http://127.0.0.1:8080/api/health
docker compose down
```

也可用 `./dev.sh docker` 构建并启动、`./dev.sh build` 只构建、`./dev.sh down` 停止服务并保留数据卷。Caddy 配置随 Web 镜像打包，修改后通过重新构建生效。

### 使用远程镜像

在 `.env` 中将 `APP_IMAGE` 和 `WEB_IMAGE` 指向镜像仓库中已发布的同一版本。API 和 worker 共用 `APP_IMAGE`。私有仓库需要先登录。

```sh
docker compose pull && docker compose up -d --no-build --wait
```

### 裸机运行

安装 Caddy，按配置说明填写 `.env`。从项目根目录安装依赖、构建前端，再分别在三个终端启动 API、worker 和 Caddy。先启动 API 初始化数据库，API 及 worker 需使用同一数据目录。可在 `.env` 设置 `DATA_DIR=./data.local`，默认路径为 `/data`。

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

### 接入富途 OpenD

共用 WorkBench 的 OpenD 时，在 `.env` 设置 `FUTU_OPEND_HOST=futu-opend`，将 `WORKBENCH_OPEND_NETWORK` 填为该容器所在网络（默认 `workbench_default`）。

```sh
docker compose -f docker-compose.yml -f deploy/docker-compose.workbench-opend.yml up -d --build --wait
```

独立运行时设置 `FUTU_OPEND_HOST=opend`、`FUTU_ACCOUNT_ID` 和 `FUTU_ACCOUNT_PWD_MD5`。默认从同级 `../workbench/futu-opend` 构建，也可通过 `OPEND_BUILD_CONTEXT` 指定路径。行情端口留在 Docker 网络内，设备验证端口默认绑定宿主机 `127.0.0.1:22222`。

```sh
docker compose --profile opend up -d --build --wait
```

首次登录或更换设备时，按需用 Telnet 连接设备验证端口。等 `/api/health` 中的 `opend.status` 为 `ok` 后，可在工作台选择「富途」并提交已收盘区间的回测。 [WorkBench OpenD 说明](https://github.com/amaoworks/WorkBench/tree/main/futu-opend) · [数据恢复步骤](docs/restore-data.md)
