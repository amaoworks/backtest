# 回测工作台

面向 1–5 位用户的独立部署回测工具。开发范围见 [MVP 计划](MVP-PLAN.md) 和 [实施规格](SPEC.md)。

## 用 Docker Compose 启动

```sh
docker compose -f deploy/compose.yaml up --build -d --wait
curl --fail http://127.0.0.1:8080/api/health
```

健康接口返回 HTTP 200，正文包含 `database`、`worker` 和 `opend`。数据库可用时 `database.status` 为 `ok`。在同一地址打开 [工作台](http://127.0.0.1:8080/)。

Compose 默认绑定本机。可将 `deploy/.env.example` 复制为 `deploy/.env` 后调整端口，再通过 `--env-file deploy/.env` 加载配置。

```sh
docker compose -f deploy/compose.yaml down
```

### 接入富途 OpenD

如果 WorkBench 已通过 Compose 运行并登录 `futu-opend`，将 `deploy/.env` 的 `FUTU_OPEND_HOST` 改为 `futu-opend`，端口保持 `11111`。`WORKBENCH_OPEND_NETWORK` 填入该容器所在的 Docker 网络，默认是 `workbench_default`。启动时叠加网络配置，由 WorkBench 管理富途登录。 [WorkBench OpenD 说明](../workbench/futu-opend/README.md#在工作台管理账号密码)

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml \
  -f deploy/compose.workbench-opend.yaml up --build -d --wait
```

独立运行时，在 `deploy/.env` 中设置 `FUTU_ACCOUNT_ID` 和 `FUTU_ACCOUNT_PWD_MD5`，使用 `FUTU_OPEND_HOST=opend`。镜像使用同级 WorkBench 仓库的 `futu-opend` 构建目录。OpenD 的程序与登录状态保存在命名卷，行情端口留在 Docker 网络内，设备验证端口默认绑定宿主机 `127.0.0.1:22222`。

```sh
chmod 600 deploy/.env
docker compose --env-file deploy/.env -f deploy/compose.yaml \
  --profile opend up --build -d --wait
```

首次登录或换设备时，按需用 Telnet 连接本机设备验证端口。查看 `/api/health` 的 `opend.status`，worker 每分钟刷新富途状态。状态为 `ok` 后，在工作台选择「富途」、`US.SPY` 和日线，提交已收盘区间的回测。

## 本地开发

Python 和 Node 版本记录在 `.python-version` 和 `.nvmrc`，使用 uv 和 pnpm 安装锁定的依赖。

```sh
uv sync --locked --project backend
pnpm --dir frontend install --frozen-lockfile
uv run --locked --project backend pre-commit install
```

分别在两个终端启动 API 和 Vite。Vite 将 `/api` 转发到本机 8000 端口。

```sh
APP_ENV=dev uv run --locked --project backend uvicorn backtest.api.main:app --reload
pnpm --dir frontend dev
```

开发环境的 API 文档位于 `/api/docs`。修改 API 后运行 `pnpm --dir frontend openapi:generate`，并提交生成的 TypeScript 声明。 [CI 检查](.github/workflows/ci.yml)

## 回测引擎与原型对照

Python 调用入口为 `backtest.engine.service.run_backtest`。默认使用 NautilusTrader，指定 `ENGINE=reference` 可运行参考引擎。 [引擎选型记录](docs/adr/0001-engine-choice.md)

```sh
node tools/prototype-golden/extract.mjs --check
uv run --locked --project backend pytest backend/tests/engine \
  --cov=backtest.engine --cov=backtest.results --cov-fail-under=90
```

运行 `node tools/prototype-golden/extract.mjs` 可从仓内 HTML 原型重新生成行情和期望结果。
