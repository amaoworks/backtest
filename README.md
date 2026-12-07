# 回测工作台

## 简介

面向 1–5 位用户的独立部署回测工具，支持导入 CSV 或通过富途 WebAPI 拉取美股 / ETF 历史行情运行策略回测。

- 引擎选型说明：[ADR 0001](docs/adr/0001-engine-choice.md)
- [内置策略与规则 JSON](docs/strategies.md)
- 数据恢复步骤：[恢复演练](docs/restore-data.md)
- CI 检查流程：[ci.yml](.github/workflows/ci.yml)
- 镜像发布流程：[release.yml](.github/workflows/release.yml)

## 策略

工作台提供买入持有、双均线交叉、日内做 T、RSI 超卖超买、布林带回归、唐奇安通道突破和固定金额定投。选择「规则构建器」可从模板开始，编辑指标、买卖条件、仓位和风控。当前配置可保存为预设，之后可载入、覆盖或删除。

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

默认只启动一个 `app` 容器，内含 Web、API 和 worker，绑定宿主机 `127.0.0.1:8080`。数据保存在当前目录 `./data` 中。健康接口返回数据库、worker 和富途行情的状态。

```sh
./dev.sh docker
curl --fail http://127.0.0.1:8080/api/health
./dev.sh down
```

也可用 `./dev.sh build` 只构建镜像。Caddy 配置随应用镜像打包，修改后通过重新构建生效。

从原先的三容器部署或旧 OpenD Compose 部署升级时，先用 `docker compose down --remove-orphans` 停掉旧容器；若原先数据在命名卷 `backtest-data` 中，可迁移到当前目录 `./data` 后再启动。

### 启用富途 WebAPI

行情走富途 REST，地址默认 `https://webapi.futunn.com`，不需要本机 OpenD。在 [开发者控制台](https://open.futunn.com/dashboard) 创建 AppKey，授权行情读取，选择 Ed25519 或 RSA-SHA256，并保存私钥。接口说明见 [富途 API 概览](https://open.futunn.com/zh-cn/api/overview/)。

#### 方式一：网页后台配置（推荐）

1. 在 `.env` 中配置 `OIDC_ADMIN_GROUPS`（逗号分隔的 YPASS 权限组名，例如 `OIDC_ADMIN_GROUPS=backtest-admin`），并确保已配置至少 32 字节的 `SESSION_SECRET`（或单独设置 `CONFIG_ENCRYPTION_KEY` 用于加密存储私钥）。
2. 管理员通过 YPASS 登录后，点击工作台右上角「行情源」打开弹窗，在「富途」页填写 AppKey、选择签名算法并粘贴或导入 `.pem` 私钥。Massive 和 Tiingo 的密钥，以及三个源的先后顺序，也在这个弹窗里配置。
3. 可先点「测试连接」当场校验签名与历史 K 线额度，点击「保存配置」后私钥以 AES-256-GCM 加密写入数据库且永不回显，API 与 Worker 自动热更新，无需重启容器。

#### 方式二：通过 `.env` 环境变量配置（作为兜底默认值）

1. 在 `.env` 中填写 AppKey，并把私钥路径指给容器内可见的文件：

```sh
FUTU_API_KEY=控制台里的 AppKey
FUTU_API_PRIVATE_KEY_FILE=/data/futu_api_ed25519.pem
# 私钥是 RSA 时改为：
# FUTU_API_SIGN_ALG=RSA-SHA256
```

2. 把 PEM 放到 `./data/futu_api_ed25519.pem`（Compose 把 `./data` 挂到 `/data`，容器启动时会把 `/data` 下文件属主调整为容器内 uid `10001`），权限设为 `600`。然后启动应用：

```sh
./dev.sh docker
```

- 未配置任何在线行情密钥时，应用仍可启动，CSV 回测可用。`/api/health` 里 `futu.status` 为 `down`。这个字段表示整条在线行情，任一已配置的源在线即为 `ok`。
- 至少有一个源可用后，工作台可以选择「在线行情」提交已收盘区间的回测。顺序默认是富途、Massive、Tiingo：前面的源先覆盖，后面的源补缺口。前复权日 K 走富途或 Tiingo 复权价；5 分钟前复权只走富途；Massive 只提供不复权。
- 历史 K 线额度按账号单独计算，和以前的 OpenD 额度不共用。分 K 的结束日在 WebAPI 中不含当天，客户端会自动把截止日加一天。

### 使用 GHCR 镜像

镜像仅由 GitHub Release 触发构建并发布到 GHCR（见下方 [发布流程](#发布流程)）：正式 Release `vX.Y.Z` 会同时推送 `ghcr.io/amaoworks/backtest:vX.Y.Z` 与 `ghcr.io/amaoworks/backtest:latest`；预发布（Pre-release）只推送对应版本标签，不更新 `latest`。私有镜像需要先在部署主机登录 GHCR。[发布工作流](.github/workflows/release.yml)

在部署主机放好 `docker-compose.yml` 和 `.env`。在 `.env` 中将 `APP_IMAGE` 设为 `ghcr.io/amaoworks/backtest:latest`（或固定版本标签，例如 `ghcr.io/amaoworks/backtest:v0.1.0`）。富途 WebAPI 推荐在网页后台配置；若采用私钥文件兜底，可放在部署目录的 `./data` 中并通过 `FUTU_API_PRIVATE_KEY_FILE` 指向容器内路径。

```sh
docker compose pull app
docker compose up -d --no-build --wait app
```

## 发布流程

所有版本发布统一遵循以下流程，**只有发布 GitHub Release（`release: published`）才会触发构建和推送 GHCR 镜像**（单独推送 Git 标签、推送分支或保存 Draft Release 均不会触发镜像构建）：

1. 确认 `main` 分支工作区干净且 CI 检查全部通过；若版本号变更，先同步更新 `backend/pyproject.toml`、`backend/src/backtest/config.py`（`app_version`）与 `frontend/package.json` 中的版本号并提交推送到 `main`。
2. 创建并推送 SemVer 附注标签（格式 `vX.Y.Z`），然后发布对应的 GitHub Release：

```sh
git tag -a v0.1.0 -m "v0.1.0"
git push origin v0.1.0
gh release create v0.1.0 --title "v0.1.0" --generate-notes
```

   - 如需发布预发布版本（不覆盖 `latest`），添加 `--prerelease` 参数（例如 `v0.2.0-rc.1`）。
3. 等待 [发布工作流](.github/workflows/release.yml) 构建完成，确认 `ghcr.io/amaoworks/backtest:vX.Y.Z`（以及正式版的 `latest`）已推送到 GHCR。
4. 在部署主机执行 `docker compose pull app && docker compose up -d --no-build --wait app` 完成升级。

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
