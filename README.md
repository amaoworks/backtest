# 回测工作台

面向 1–5 位用户的独立部署回测工具。开发范围见 [MVP 计划](MVP-PLAN.md) 和 [实施规格](SPEC.md)。

## 用 Docker Compose 启动

```sh
docker compose -f deploy/compose.yaml up --build -d --wait
curl --fail http://127.0.0.1:8080/api/health
```

健康接口返回 HTTP 200 和 `{"status":"ok"}`。在同一地址打开 [工作台](http://127.0.0.1:8080/) 可看到 API 连接状态。第 0 步的健康接口验证 API 进程存活，数据库、worker 和 OpenD 的就绪检查在接入对应服务时实现。

Compose 默认绑定本机。可将 `deploy/.env.example` 复制为 `deploy/.env` 后调整端口，再通过 `--env-file deploy/.env` 加载配置。

```sh
docker compose -f deploy/compose.yaml down
```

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
