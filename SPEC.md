# 回测工作台 MVP 实施规格（SPEC）

> 版本 v1.0 · 2026-12-03 · 配套 [MVP-PLAN.md](./MVP-PLAN.md)
>
> 本文是开发执行依据。计划文档说明"做什么、按什么顺序做"，本文说明"每一处具体怎么做、怎么验收"。两者冲突时以本文为准，并同步修订计划。

## 目录

1. [目标、范围与非目标](#1-目标范围与非目标)
2. [术语与约定](#2-术语与约定)
3. [系统架构](#3-系统架构)
4. [仓库结构与工程规范](#4-仓库结构与工程规范)
5. [行情数据规范](#5-行情数据规范)
6. [回测规则规范（引擎语义）](#6-回测规则规范引擎语义)
7. [指标与对比规范](#7-指标与对比规范)
8. [引擎实现与 NautilusTrader 决策门](#8-引擎实现与-nautilustrader-决策门)
9. [任务队列与持久化](#9-任务队列与持久化)
10. [结果格式与导出](#10-结果格式与导出)
11. [REST API](#11-rest-api)
12. [身份认证与安全](#12-身份认证与安全)
13. [前端规范](#13-前端规范)
14. [部署与运维](#14-部署与运维)
15. [测试策略](#15-测试策略)
16. [里程碑、任务清单与验收](#16-里程碑任务清单与验收)
17. [风险登记](#17-风险登记)
18. [待确认事项](#18-待确认事项)
19. [附录](#19-附录)

---

## 1. 目标、范围与非目标

### 1.1 目标

在单台主机上独立部署一个网页回测工作台，供 1–5 位经 YPASS 认证并在准入名单内的用户使用。用户选择富途历史行情（或上传 CSV）和内置策略，提交回测任务，查看策略相对基准的表现，并从收益曲线下钻到具体交易日、K 线和订单事件。交互沿用原型 [backtest-workbench.html](./docs/prototype/backtest-workbench.html) 的「回测设置 → 回测表现 → 交易复盘 → 实验对比」流程。

### 1.2 MVP 范围

| 类别 | 包含 |
| --- | --- |
| 标的 | 美股、ETF，单标的，美元 |
| 周期 | 日线（`1d`）、5 分钟线（`5m`），仅美东常规交易时段（RTH） |
| 数据源 | 富途 OpenD 历史 K 线；用户上传 CSV |
| 策略 | 买入持有 `buy_hold`、双均线交叉 `sma_cross`、日内做 T `intraday_t` |
| 交易约束 | 整股、只做多、无杠杆、无融资融券、不计股息现金流 |
| 结果 | 摘要指标、累计盈亏/相对基准/回撤曲线、K 线 + 成交标记 + 持仓、订单事件表、日内回放 |
| 历史 | 按账号保存全部任务与参数；从历史再发起；同快照复跑；两次结果叠加对比 |
| 导出 | 成交 CSV、结果 JSON（兼容原型 `schemaVersion: 1`） |

### 1.3 非目标（MVP 明确不做）

- 可视化规则编辑器、RSI、通道突破、MACD、自定义策略、外部 Python 结果导入（原型已有，后续迭代）。
- 参数扫描、多标的组合、盘前盘后/夜盘、期权/期货/外汇、做空。
- 年化收益、夏普、索提诺等风险调整指标。
- 实盘或模拟盘下单。
- 管理后台页面（准入名单用配置文件维护）。
- 多机部署、水平扩展。

---

## 2. 术语与约定

| 术语 | 定义 |
| --- | --- |
| A 组 / 基准 | 原型中的 `pnlA`。普通策略为"同初始资金的买入持有"；做 T 为"持有相同底仓" |
| B 组 / 策略 | 原型中的 `pnlB`，用户所选策略 |
| 交易日（session） | 纽交所（XNYS）的一个交易日，以美东日期标识 `YYYY-MM-DD` |
| K 线时间标签 | **K 线结束时间**（美东墙钟），如 `09:35` 表示 09:30–09:35；日线统一标 `16:00`（与原型一致） |
| 预热区间 | 回测起始日之前、仅用于计算指标的 K 线，不产生交易、不计入结果 |
| 快照（snapshot） | 一次任务实际使用的全部 K 线（含预热），落盘后不可变 |
| `snapshot_hash` | 快照的规范化内容哈希（含预热），用于复跑 |
| `market_hash` | 仅回测区间内 K 线的规范化内容哈希，即"行情版本"，用于对比兼容判断 |
| bp / 基点 | 0.01% |
| ET | `America/New_York`，界面所有时间均以 ET 显示并标注 |

**数值约定**

- 金额、价格内部用 IEEE 754 双精度浮点（与原型 JS 一致，便于逐笔对齐）。不用 `Decimal` 参与撮合计算。
- **限价取整**使用"四舍五入到分、0.5 向上"（等价 JS `Math.round(x*100)/100`），实现为 `math.floor(x * 100 + 0.5) / 100`。**禁止使用 Python 内置 `round()`**（银行家舍入，会与原型不一致）。
- 市价单含滑点的成交价**不取整**（与原型一致）。
- 展示：金额 2 位小数，百分比 2 位小数，股数整数千分位。

---

## 3. 系统架构

```mermaid
flowchart LR
  B["浏览器 (React SPA)"] -- HTTPS --> W["web: Caddy<br/>静态文件 + /api 反代"]
  W --> A["api: FastAPI (uvicorn)"]
  A <--> D[("SQLite (WAL)<br/>/data/app.db")]
  A --> F["/data 文件区<br/>缓存/快照/结果/上传"]
  K["worker: 任务进程"] <--> D
  K --> F
  K -- "futu-api (11111, 私网)" --> O["OpenD 10.9.x"]
  A -- "OIDC (授权码+PKCE)" --> Y["YPASS"]
  B -. "登录跳转" .-> Y
```

| 组件 | 职责 | 进程/容器 |
| --- | --- | --- |
| `web` | 托管前端静态文件；`/api/*` 反代到 `api`；TLS 终止；安全响应头 | Caddy |
| `api` | 认证会话、参数校验、任务入队/查询、结果切片读取、导出、上传 | uvicorn 单进程 |
| `worker` | 领取任务；行情获取/缓存/快照；运行引擎；计算指标；写结果 | 独立进程，每个任务在子进程内执行 |
| `opend` | 富途行情网关 | 复用 WorkBench 的 OpenD 容器，或本项目 compose 的可选 profile |
| SQLite | 用户、会话、任务、上传、缓存覆盖、快照元数据 | 文件（WAL 模式） |
| `/data` | Parquet 行情缓存、快照、结果文件、上传文件 | Docker 命名卷 |

**关键设计原则**

1. 指标、基准、费用、滑点**只在后端计算**，前端只展示后端结果。
2. 引擎通过统一接口 `Engine.run(snapshot, config) -> RawResult` 调用，便于在 NautilusTrader 与参考引擎之间切换（见 §8）。
3. 结果写入后不可变；"复跑"产生新任务和新结果。

---

## 4. 仓库结构与工程规范

### 4.1 目录结构

```text
backtest/
├── MVP-PLAN.md
├── SPEC.md
├── docs/
│   ├── prototype/backtest-workbench.html   # 原型（唯一权威副本）
│   └── adr/                                 # 架构决策记录
│       └── 0001-engine-choice.md            # 第 1 步产出
├── backend/
│   ├── pyproject.toml / uv.lock
│   ├── alembic.ini, migrations/
│   ├── src/backtest/
│   │   ├── config.py                # pydantic-settings，读取环境变量
│   │   ├── api/                     # FastAPI app、路由、依赖、Pydantic 模型
│   │   ├── auth/                    # OIDC、会话、准入名单
│   │   ├── data/                    # futu_client、cache、calendar、csv_import、snapshot、validate
│   │   ├── engine/
│   │   │   ├── base.py              # Engine 接口、RawResult/Event/BarState 数据类
│   │   │   ├── reference/           # 参考引擎（原型逻辑的 Python 移植）
│   │   │   └── nautilus/            # NautilusTrader 适配（若决策门通过）
│   │   ├── strategies/              # 策略参数 schema、校验、默认值、描述
│   │   ├── results/                 # metrics、builder（组装 schemaVersion 1）、export
│   │   ├── jobs/                    # queue（领取/状态机）、worker、runner（子进程）
│   │   └── db/                      # SQLAlchemy 模型、session
│   └── tests/
│       ├── fixtures/prototype/      # 原型样本行情与 golden 期望结果
│       ├── unit/  engine/  data/  api/
├── frontend/
│   ├── package.json / pnpm-lock.yaml, vite.config.ts, tsconfig.json
│   ├── src/{api,app,features/{setup,overview,review,history},charts,components,lib}
│   └── tests/{unit,e2e}
├── tools/prototype-golden/extract.mjs    # 从原型生成 golden 用例
└── deploy/
    ├── compose.yaml, Caddyfile, .env.example
    ├── allowlist.example.yaml
    └── scripts/{backup.sh,restore.md}
```

### 4.2 技术栈与版本锁定

| 层 | 选型 | 锁定方式 |
| --- | --- | --- |
| Python | 3.12 | `.python-version` |
| 依赖管理 | uv | `uv.lock` 提交入库 |
| Web | FastAPI、uvicorn、pydantic v2、pydantic-settings | 精确版本 |
| 认证 | Authlib（Starlette 集成）、itsdangerous | 精确版本 |
| ORM/迁移 | SQLAlchemy 2.x、Alembic | 精确版本 |
| 数据 | pandas、pyarrow、exchange_calendars | 精确版本 |
| 引擎 | nautilus_trader | **第 0 步确定精确版本**，写入 ADR |
| 行情 SDK | futu-api | **必须与 OpenD 10.9.x 兼容**（WorkBench 固定 10.9.6908），第 0 步实测后锁定 |
| 前端 | React 19、TypeScript 5.x、Vite、React Router、TanStack Query、zod | pnpm lockfile |
| 图表 | Lightweight Charts **5.x**（使用 panes 与 `createSeriesMarkers` API） | 精确版本 |
| 类型共享 | `openapi-typescript` 从后端 OpenAPI 生成 TS 类型 | CI 校验生成物无差异 |
| Node | 当前 LTS | `.nvmrc` |

### 4.3 工程规范

- 后端：`ruff`（lint + format）、`pyright`（strict 于 `engine/`、`results/`、`data/`）、`pytest`、覆盖率门槛 `engine/` + `results/` ≥ 90%。
- 前端：`eslint`、`prettier`、`vitest`、`playwright`。
- 提交前 `pre-commit`；CI 执行 lint、类型检查、单测、golden 测试、前端构建、OpenAPI 类型差异检查。
- 所有配置通过环境变量（见 §14.3），禁止在代码中硬编码凭据。
- 架构性决定写 ADR（`docs/adr/NNNN-title.md`：背景、选项、决定、后果）。

---

## 5. 行情数据规范

### 5.1 规范化 K 线模型

所有来源（富途、CSV、原型样本）进入系统后统一为下表结构，按 `ts_close` 升序、唯一：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `symbol` | str | 富途代码，如 `US.SPY`；CSV 为用户填写值 |
| `period` | enum | `1d` / `5m` |
| `session` | enum | 固定 `RTH` |
| `adjustment` | enum | `qfq`（前复权）/ `none`（不复权）/ `unknown`（仅 CSV） |
| `trading_date` | date | 美东交易日 |
| `ts_open` | int64 | K 线开始时刻，UTC 纳秒 |
| `ts_close` | int64 | K 线结束时刻，UTC 纳秒（日线为该日实际收盘时刻：16:00 或提早收市 13:00） |
| `time_label` | str | ET 结束时间 `HH:MM`；日线固定 `16:00` |
| `open/high/low/close` | float64 | > 0，且 `low ≤ min(open,close)`、`high ≥ max(open,close)` |
| `volume` | float64 \| null | ≥ 0 |

### 5.2 富途适配

**调用**

```python
quote_ctx.request_history_kline(
    code="US.SPY", start="YYYY-MM-DD", end="YYYY-MM-DD",
    ktype=KLType.K_DAY | KLType.K_5M,
    autype=AuType.QFQ | AuType.NONE,
    extended_time=False,            # 只取常规时段
    max_count=1000, page_req_key=key,  # 分页直至 key 为 None
)
```

**规则**

1. **限频**：客户端令牌桶，默认每 30 秒不超过 50 次历史 K 线请求（低于官方上限，留余量；第 2 步实测后调整 `FUTU_RATE_LIMIT_PER_30S`）。
2. **额度**：每次拉取新标的前调用 `get_history_kl_quota()`，记录已用/剩余到日志和 `/api/admin/futu`；剩余为 0 且标的未在 30 天额度窗口内 → 失败 `FUTU_QUOTA_EXCEEDED`。
3. **时间转换**：`time_key` 为美东墙钟字符串，用 `zoneinfo("America/New_York")` 本地化后转 UTC。**第 2 步必须实测确认** 5 分钟线 `time_key` 是开始还是结束时间、是否包含 09:30 那一根，并把结论写入 `data/futu_client.py` 顶部注释和单测。规范化后：正常交易日 78 根（`09:35`…`16:00`），提早收市日 42 根（`09:35`…`13:00`）。
4. **代码校验**：提交前 `GET /api/symbols/{code}` 调 `get_stock_basicinfo` 校验存在且为股票/ETF。
5. **错误映射**：连接失败 → `DATA_SOURCE_UNAVAILABLE`；权限不足 → `FUTU_PERMISSION_DENIED`；额度 → `FUTU_QUOTA_EXCEEDED`。
6. **连接**：`worker` 父进程持有单例 `OpenQuoteContext`（配合客户端令牌桶做全局限频），断线自动重连 3 次（指数退避 1/2/4 秒），并定期把 OpenD 连通与额度信息写入 SQLite `workers` 表供 `/api/health`、`/api/admin/futu` 读取。`api` 进程仅在 `GET /api/symbols/{code}` 时通过带互斥锁与 5 分钟结果缓存的只读连接查询 OpenD。OpenD 的 11111 端口仅私网可达。

### 5.3 交易日历与完整性校验

- 使用 `exchange_calendars` 的 `XNYS` 获取交易日、提早收市。
- 用户选择的开始/结束日若非交易日，分别吸附到之后/之前最近的交易日，并在结果 `meta.warnings` 中注明。
- 结束日不得晚于"最后一个已完整收盘的交易日"（当前 ET 时间晚于该日收盘 + 15 分钟才算完整）。
- 完整性分类（逐交易日比对期望 K 线集合）：

| 情况 | 判定 | 处理 |
| --- | --- | --- |
| 日历休市日无数据 | 休市 | 正常 |
| 提早收市日只有 42 根 | 提早收市 | 正常，`meta.warnings` 不记录 |
| 某交易日整天无数据 | 数据缺失 | 失败 `DATA_INSUFFICIENT`，列出缺失日期 |
| 日内缺少部分 K 线，且全区间缺失率 ≤ 0.5% | 轻微缺口 | 继续运行，`meta.warnings` 列出缺口 |
| 日内缺失率 > 0.5% | 数据不足 | 失败 `DATA_INSUFFICIENT` |
| 出现日历外或 RTH 外的 K 线 | 异常数据 | 丢弃并记 warning |

### 5.4 复权口径

- **默认 `qfq`（前复权）**，与富途 SDK 默认一致；可选 `none`。`none` 下若区间内有拆股，界面提示"不复权数据包含拆合股跳变，整股持仓结果可能失真"。
- 不以现金记入股息。前复权价格已体现除权除息调整（以富途口径为准），因此买入持有的结果近似总收益口径。在界面"数据口径"说明里写明。
- 同一任务的日线和 5 分钟线（若后续需要混用）必须同一复权口径。

### 5.5 缓存

- 键：`(symbol, period, adjustment)`。存储：`/data/cache/futu/{symbol}/{period}/{adjustment}/gen-{n}/{yyyy}.parquet`。
- `coverage_segments` 表记录每个键已覆盖的连续交易日区间与 `generation`。
- 请求区间完全覆盖 → 直接读缓存；部分覆盖 → 只补拉缺失段。
- **前复权失效检测**：补拉时纳入缺失段前后紧邻的已缓存交易日。若重叠日 OHLC 与缓存不一致（相对误差 > 1e-9），则 `generation + 1`，按新代拉取原缓存和本次所需区间。旧代文件保留到无快照引用后由 GC 清理。
- 从不含行情文件的备份恢复后，缺少文件或交易日的区间按缓存未命中处理。
- 只缓存已完整收盘的交易日。

### 5.6 快照与哈希

- 任务运行时从缓存/上传数据中截取 `[预热起点, 结束日]` 写入 `/data/snapshots/{hash[:2]}/{snapshot_hash}.parquet`，已存在则复用（内容寻址）。
- **规范化序列化**：每根 K 线一行 `f"{ts_close}|{open:.6f}|{high:.6f}|{low:.6f}|{close:.6f}|{volume or ''}\n"`，前置一行头部 `f"{symbol}|{period}|{adjustment}|RTH\n"`，对整体 UTF-8 字节做 SHA-256。
- `snapshot_hash`：覆盖全部快照行（含预热）。`market_hash`：只覆盖区间内的行（不同策略预热长度不同，但只要区间行情一致即可对比）。
- 快照元数据入 `snapshots` 表；任务记录 `snapshot_hash` 与 `market_hash`。

### 5.7 预热区间

| 策略 | 需要的预热 K 线数 |
| --- | --- |
| `buy_hold` | 0 |
| `sma_cross` | `slow + 1`（保证区间首根即可判断交叉） |
| `intraday_t` | 0 |

- 日线：向前取 `slow + 1` 个交易日。5 分钟线：向前取 `ceil((slow + 1) / 78) + 1` 个交易日。
- 可用历史不足（如标的上市时间短）时照常运行，指标在数据够长后才有值，并在 `meta.warnings` 记录"预热不足 N 根"。与原型行为一致。

### 5.8 CSV 上传

**格式（兼容原型）**

- UTF-8（可带 BOM），逗号分隔，首行表头，字段名不区分大小写、不可重复。
- 时间列：`timestamp` / `datetime` / `date` 三选一（优先级依次），可附加 `time` 列。格式 `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM[:SS]`。
- 必需：`open,high,low,close`；可选：`volume`。
- 只有日期 → 日线；带时间 → 分时。同一文件不得混合。

**上传时用户必须填写**：`symbol`、`timezone`（IANA，默认 `America/New_York`）、`time_semantics`（`bar_end` 默认 / `bar_start`）、`adjustment`（`qfq` / `none` / `unknown`）。

**校验**（任一失败即拒绝并返回行号）

- 文件 ≤ 15 MB，记录 1–120,000 条，交易日 ≤ 1,500，单日 ≤ 10,000 条（同原型）。
- OHLC 为有限正数、≤ 1e9，且满足 §5.1 的高低关系；`volume` ≥ 0。
- 同一时间戳不得重复。
- 分时数据换算为 ET 后应落在 RTH 内并对齐 5 分钟网格（`bar_end` 为 `09:35`–`16:00`；`bar_start` 为 `09:30`–`15:55`，规范化时加 5 分钟转为 `bar_end`）；不满足时拒绝并提示（MVP 只支持 5 分钟 RTH）。
- 通过后规范化存为 `/data/uploads/{user_id}/{upload_id}.parquet`，计算 `data_hash`。原始文件不保留。
- 上传数据仅属于上传者，其他用户不可见、不可用。

---

## 6. 回测规则规范（引擎语义）

> 本节是撮合与记账的**唯一权威语义**，逐条对应原型 `simulateRules`、`simulateIntraday`、`makeBenchmark`、`riskExit`、`execution` 的实现。golden 测试以原型输出为准；如需偏离原型，必须先修改本节并记录 ADR。

### 6.1 通用执行模型

设 `fee = fee_bps / 10000`，`slip = slippage_bps / 10000`，`extra` 为每股附加成本（仅做 T 使用，见 §6.5）。

| 函数 | 定义 |
| --- | --- |
| 市价成交价 | 买：`raw × (1 + slip)`；卖：`raw × (1 − slip)`。不取整 |
| 费用 | `fee_amount(price, qty, extra=0) = qty × (price × fee + extra)` |
| 可买股数 | `affordable(cash, price, extra=0) = max(0, floor((cash + 1e-8) / (price × (1 + fee) + extra)))` |
| 买入成本 | `qty × price + fee_amount` |
| 卖出所得 | `qty × price − fee_amount` |
| 估值 | 每根 K 线收盘：`equity = cash + total_position × close`；`pnl = equity − capital` |

- 限价单成交不加滑点。
- 现金不得为负；整股；只做多。
- 回测区间末尾**不强制平仓**（买入持有、双均线），未平仓持仓按最后收盘价估值。

### 6.2 基准（A 组）

**普通策略（`buy_hold`、`sma_cross`）**：在区间第一根 K 线开盘按市价买入。`fill = open₀ × (1 + slip)`，`qty = affordable(capital, fill)`，`cost = qty × fill + fee_amount(fill, qty)`。每根 K 线 `pnlA = qty × close − cost`。不卖出。基准使用 100% 资金，与策略的投入比例无关，但使用相同的费率和滑点。

**做 T（`intraday_t`）**：`qty = base_shares`，其余同上。若 `cost > capital` → 失败 `INSUFFICIENT_CAPITAL`（"初始资金不足以买入设定的底仓"）。

### 6.3 `buy_hold` 买入持有

1. 区间第一根 K 线开盘：`price = open × (1 + slip)`，`qty = affordable(cash, price)`（100% 现金，忽略投入比例），成交。`qty = 0` 时不成交，也不记撤单事件（与原型一致）。
2. 之后不再交易；不适用止损止盈。
3. 事件：首根 1 条 `fill BUY`（订单号 1）。

### 6.4 `sma_cross` 双均线交叉

**参数**

| 参数 | 键 | 默认 | 范围 | 约束 |
| --- | --- | --- | --- | --- |
| 短均线 | `fast` | 10 | 1–499，整数 | `fast < slow` |
| 长均线 | `slow` | 30 | 2–500，整数 | |
| 单次投入 | `allocation_pct` | 100 | 1–100，步长 0.1 | 占当时可用现金 |
| 止损 | `stop_loss_pct` | 0 | 0–99，步长 0.1 | 0 = 关闭 |
| 止盈 | `take_profit_pct` | 0 | 0–500，步长 0.1 | 0 = 关闭 |

**指标**：`SMA(n)` 为收盘价的简单移动平均，在"预热 + 区间"的连续 K 线序列上计算，不足 `n` 根时为空值。周期按 K 线根数计（5 分钟线回测时即 5 分钟根数，可跨日）。

**信号**（在第 `i` 根收盘时判断）

- 金叉：`SMAf[i−1] ≤ SMAs[i−1]` 且 `SMAf[i] > SMAs[i]`（四个值均非空）。
- 死叉：`SMAf[i−1] ≥ SMAs[i−1]` 且 `SMAf[i] < SMAs[i]`。

**逐根处理顺序**（对区间内每根 K 线 `i`，严格按此顺序）

1. **执行挂起订单（开盘）**
   - 挂起买单：`price = open × (1 + slip)`；`qty = affordable(cash × allocation_pct/100, price)`（按开盘时现金重新计算）。`qty > 0` 则成交：`cost_basis = qty × price + fee`，`entry_price = price`，`cash −= cost_basis`，`position = qty`。`qty = 0` 则记 `cancel BUY`（数量填挂单时的估算股数，原因"开盘可用现金不足以买入一整股"）。
   - 挂起卖单：全部持仓按 `open × (1 − slip)` 卖出；`realized_pnl = 卖出所得 − cost_basis`。
   - 清空挂起订单。
2. **止损止盈**（持仓 > 0 时，**包括刚在本根开盘建仓的那一根**）
   - `stop = entry_price × (1 − SL%)`，`target = entry_price × (1 + TP%)`（关闭的一侧不检查）。
   - 判定顺序：① `open ≤ stop` → 按 `open` 出场；② `open ≥ target` → 按 `open` 出场；③ `low ≤ stop` → 按 `stop` 出场（若同时 `high ≥ target`，仍按止损，原因注明"同根同时触及，止损优先"）；④ `high ≥ target` → 按 `target` 出场。
   - 出场价再按市价卖出加滑点：`exit × (1 − slip)`。新建订单号。
3. **生成信号（收盘）**：若 `i` 不是区间最后一根：
   - 无持仓且金叉 → 挂起买单；有持仓且死叉 → 挂起卖单。
   - 估算数量：卖为全部持仓；买为 `affordable(cash × allocation_pct/100, close × (1 + slip))`。估算为 0 时不挂单。
   - 记 `submit` 事件（价格 = 收盘价，数量 = 估算值，注明"下一根开盘模拟执行，价格与数量为信号时估算"）。
   - 注意：第 2 步刚止损出场后，同一根收盘仍可产生新的买入信号。
4. **估值**：`pnlB = cash + position × close − capital`。

### 6.5 `intraday_t` 日内做 T

**适用**：只支持 `5m`。区间内至少有一个交易日 ≥ 3 根 K 线，否则失败 `VALIDATION_ERROR`。不适用投入比例与止损止盈。

**参数**

| 参数 | 键 | 默认 | 范围 |
| --- | --- | --- | --- |
| 底仓股数 | `base_shares` | 100 | 0–10,000 整数 |
| 每单股数 | `order_shares` | 100 | 1–10,000 整数 |
| 最高总持股 | `max_shares` | 200 | 1–20,000 整数，且 `≥ base_shares` |
| 回落买入（美分） | `entry_cents` | 6 | 1–20,000 整数 |
| 反弹止盈（美分） | `target_cents` | 13 | 1–20,000 整数 |
| 额外往返成本（美分/股） | `cost_cents` | 0 | 0–1,000，步长 0.5 |
| 限价成交模型 | `fill_rule` | `through` | `through`（穿过 1¢）/ `touch`（触价） |

**派生量**

- `size = min(order_shares, max_shares − base_shares)`；`size ≤ 0` 时永不挂单（只持底仓）。
- `extra = cost_cents / 200`（美元/股/单边；往返美分平摊到两边）。
- `pen = 0.01`（`through`）或 `0`（`touch`）。

**状态**：`cash = capital − 底仓成本`；`position` 为**底仓之外**的附加仓位；全局最多一张工作订单；`cost_basis` 为当前附加仓位的买入成本（含费用）。工作订单在每个交易日开始时为空。

**底仓**：与基准共用（§6.2）。`base_shares > 0` 时，在第一个交易日第一根 K 线记一条 `fill BUY`（数量 `base_shares`，价格 = 基准成交价，费用不含 `extra`），订单号 1；`base_shares = 0` 时不记此事件，订单号从第一张做 T 订单开始。

**逐根处理**（交易日内第 `i` 根，`remaining = 当日根数 − 1 − i`，三选一）

1. **当日最后一根（`remaining = 0`）**：若有工作订单 → 记 `cancel`（"收盘前撤销剩余限价单"），不再检查成交；若 `position > 0` → 按 `close × (1 − slip)` 市价卖出全部附加仓位（费用含 `extra`），`realized_pnl = 所得 − cost_basis`。即**尾盘撤单并恢复底仓**，成交在最后一根的收盘价。
2. **否则若有工作订单**
   - 阈值：买 `t = round2(limit − pen)`，卖 `t = round2(limit + pen)`。
   - 买单 `low ≤ t` 或卖单 `high ≥ t` → **按限价成交**（跳空时也按限价，不按开盘价），费用含 `extra`。
   - 买单成交后，在**同一根**立即挂卖单：`limit = round2(买入限价 + target_cents/100)`，数量相同，从下一根开始参与撮合。
   - 买单未成交且 `i − 挂单根序号 ≥ 3` → 记 `cancel`（"连续三根未达到买单成交条件"）。即挂单后的第 1、2、3 根参与撮合，第 3 根仍未成交则在该根撤单。
   - 卖单不设等待上限，直到成交或尾盘撤单。
3. **否则若 `size > 0` 且 `remaining > 1`**（倒数第二根不再挂新买单）：`limit = round2(close − entry_cents/100)`；`qty = limit > 0 ? min(size, affordable(cash, limit, extra)) : 0`；`qty > 0` 则挂买单并记 `submit`（"本根结束后挂单，下一根才参与模拟成交"）。

**估值**：`total = base_shares + position`；`pnlA = base_shares × close − 底仓成本`；`pnlB = cash + total × close − capital`。

**说明**：因为同一时刻最多一张工作订单，附加仓位最多为 `size`；撤单或卖单成交的那一根不会同时挂新单，下一根收盘才可能再挂。

### 6.6 订单事件模型

| 字段 | 说明 |
| --- | --- |
| `kind` | `submit` / `fill` / `cancel` |
| `side` | `BUY` / `SELL` |
| `barIndex` | 当日 K 线下标 |
| `ts` | 新增：事件所在 K 线的 `ts_close`（ISO 8601，ET 偏移） |
| `price` | 委托价/成交价/撤单时的委托价 |
| `quantity` | 股数 |
| `orderId` | 任务内自增整数，从 1 开始 |
| `fee` | 仅 `fill` |
| `realizedPnl` | 仅平仓 `fill`（卖出） |
| `reasonCode` | 新增：机器可读原因，见附录 B |
| `reason` | 中文说明，内容参照原型文案 |

同一根 K 线内事件按发生顺序排列（例如：开盘成交 → 止损 → 收盘信号）。

### 6.7 参数校验汇总

| 字段 | 范围 |
| --- | --- |
| `capital` | 1 – 1,000,000,000，步长 0.01 |
| `fee_bps` | 0 – 100，步长 0.1，默认 1 |
| `slippage_bps` | 0 – 100，步长 0.1，默认 2 |
| `start ≤ end` | 必须 |
| 区间长度 | `5m` ≤ 366 自然日（`MAX_RANGE_5M_DAYS`）；`1d` ≤ 7,300 自然日（`MAX_RANGE_1D_DAYS`） |
| 策略 × 周期 | `buy_hold`：1d/5m；`sma_cross`：1d/5m；`intraday_t`：仅 5m |

---

## 7. 指标与对比规范

### 7.1 摘要指标（对应原型 `summarize`）

在**每一根** K 线上遍历 A、B 两组的 `pnl` 序列（5 分钟回测即按 5 分钟粒度）：

| 指标 | 定义 |
| --- | --- |
| 净盈亏 | `pnlB_last` |
| 净收益率 | `pnlB_last / capital` |
| 相对基准 | `pnlB_last − pnlA_last`（金额差，**不是**收益率比值） |
| 最大回撤（金额） | `peak` 初值 0，逐根 `peak = max(peak, pnl)`，`dd = max(dd, peak − pnl)` |
| 最大回撤（%） | `max((peak − pnl) / (capital + peak))` |
| 已平交易数 | 带 `realizedPnl` 的 `fill` 事件数（每次卖出成交算一笔） |
| 胜率 | `realizedPnl > 1e-8` 的笔数 / 已平交易数；为 0 笔时显示 `—` |
| 峰值持股 | 所有 K 线 `|position|` 的最大值（做 T 含底仓） |
| 总费用 | 新增：全部 `fill.fee` 之和 |
| 期末未平仓 | 新增：最后一根的持仓股数与浮动盈亏 |

A、B 两组都计算最大回撤（金额与百分比）。

**逐日序列**（概览图与交易日列表用）

- `pnlA`、`pnlB`：当日最后一根的值。
- `delta = pnlB − pnlA`。
- `dailyPnl = pnlB_today − pnlB_prev`（首日相对 0），`dailyDelta` 同理。
- `periodDrawA/B`：当日最后一根的回撤百分比（`capital` 有效时），否则为金额。
- `worstDay`：`dailyPnl` 最小的第一天。`lastFill`：最后一个 `fill` 事件的位置。

### 7.2 对比兼容规则

- `compareKey = f"{market_hash}|{first_date}|{last_date}|{capital}"`。
- `benchmarkKey = f"{base_shares if intraday_t else 'hold'}|{fee_bps}|{slippage_bps}"`。
- 两个结果**可叠加**，当且仅当 `compareKey` 相同且交易日列表完全一致。
- **"相对基准"视图叠加**还要求 `benchmarkKey` 相同；不满足时提示"两次回测的基准不同，可切换到累计盈亏或回撤查看叠加"。
- MVP 只支持叠加 1 个参考结果（同原型）。

### 7.3 一致性要求

- 指标只由 `results/metrics.py` 计算，结果 JSON 与 API 摘要使用同一份计算结果。前端不重算。
- 对任意结果，`summary` 值必须能由 `days[].bars[]`、`days[].events[]` 重新计算得到（测试中校验）。

---

## 8. 引擎实现与 NautilusTrader 决策门

### 8.1 引擎接口

```python
class Engine(Protocol):
    name: str
    version: str
    def run(self, snapshot: Snapshot, config: RunConfig) -> RawResult: ...

@dataclass(frozen=True)
class RawResult:
    days: list[DayResult]          # 每日 bars(含 position/pnlA/pnlB) 与 events
    benchmark: BenchmarkInfo
    warnings: list[str]
```

`results/builder.py` 把 `RawResult` 与指标组装为 §10 的结果 JSON。

### 8.2 参考引擎（必须实现）

- `engine/reference/` 把原型的 `simulateRules`、`simulateIntraday` 逐行移植到 Python，作为 golden 测试的**对照基准**。
- 约 300 行纯 Python，无第三方依赖，确定性。
- 无论最终选哪个引擎，参考引擎都要保留，作为回归测试的对照。

### 8.3 NautilusTrader 适配要点

原型语义与 NautilusTrader 默认 K 线撮合存在以下已知差异，第 1 步逐项验证：

| # | 原型语义 | NautilusTrader 默认行为 | 候选实现 |
| --- | --- | --- | --- |
| N1 | 收盘信号、下一根开盘成交 | `on_bar` 中提交的市价单按当前 K 线收盘价撮合 | 将每根 K 线拆为"开盘 tick + K 线"两段数据，在开盘 tick 回调中提交挂起订单 |
| N2 | 市价滑点按 bp 比例 | `FillModel` 按 tick 数概率滑点 | 自定义 FillModel（覆盖撮合用订单簿），或策略侧以含滑点价提交可立即成交的限价单 |
| N3 | 费用 = 比例 + 每股附加 | 内置 Maker/Taker 比例 | 自定义 `FeeModel` 子类 |
| N4 | 限价单触价/穿过 1¢，按限价成交（跳空不改善） | 价格穿越即成交，可能按更优价成交 | 策略侧自行判定，满足条件时提交按限价立即成交的订单 |
| N5 | 同根同时触及止损止盈时止损优先 | 默认 O→H→L→C 顺序，止盈先到 | 策略侧在开盘 tick/K 线回调中自行判定风控，不使用挂单式止损止盈 |
| N6 | 做 T 尾盘按最后一根收盘价恢复底仓 | 与默认一致（`on_bar` 内市价单按收盘价） | 直接使用 |
| N7 | 整股、现金账户、只做多 | 支持 | `Equity` 合约，`size_increment=1`，CASH 账户；价格精度需容纳不取整的滑点价（建议 `price_precision=6`） |

### 8.4 决策门（第 1 步结束时）

- **时间盒**：NautilusTrader 适配最多 4 个工作日。
- **通过条件**：NautilusTrader 引擎通过 §15.2 全部 golden 用例（容差见 §15.2），且 N1–N5 的实现没有依赖未公开接口或修改 NautilusTrader 源码。
- **结论 A（通过）**：MVP 使用 NautilusTrader 引擎；参考引擎仅用于测试。
- **结论 B（未通过）**：MVP 使用参考引擎上线，结果中 `meta.engine.name = "reference"`；NautilusTrader 推迟到参数扫描/多标的迭代再引入。逐笔差异与原因记录在 ADR。
- 结论写入 `docs/adr/0001-engine-choice.md`，后续步骤不依赖具体引擎。

第 1 步采用结论 A，默认引擎为 NautilusTrader。 [ADR 0001](./docs/adr/0001-engine-choice.md)

---

## 9. 任务队列与持久化

### 9.1 SQLite 配置

- `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`
- 数据库只能放在本机卷上（不得放在 NFS/SMB）。
- 主键使用 ULID（字符串），避免可枚举。
- 迁移用 Alembic，启动时 `api` 自动执行 `upgrade head`（worker 等待迁移完成）。

### 9.2 表结构

```sql
users(
  id TEXT PRIMARY KEY, issuer TEXT NOT NULL, sub TEXT NOT NULL,
  username TEXT, email TEXT, display_name TEXT, role TEXT NOT NULL DEFAULT 'user', -- user|admin
  created_at, last_login_at, UNIQUE(issuer, sub))

sessions(
  id_hash TEXT PRIMARY KEY,          -- SHA-256(会话令牌)，令牌本身只在 Cookie 中
  user_id TEXT NOT NULL REFERENCES users(id),
  id_token TEXT,                     -- 用于 RP 发起登出的 id_token_hint
  created_at, last_seen_at, expires_at, user_agent, ip)

uploads(
  id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
  filename TEXT, symbol TEXT, period TEXT, timezone TEXT, time_semantics TEXT, adjustment TEXT,
  rows INTEGER, first_date TEXT, last_date TEXT, data_hash TEXT, path TEXT,
  created_at, deleted_at)

coverage_segments(
  symbol, period, adjustment, generation INTEGER, start_date, end_date, fetched_at,
  PRIMARY KEY(symbol, period, adjustment, generation, start_date))

snapshots(
  hash TEXT PRIMARY KEY, source TEXT, symbol, period, adjustment,
  first_ts, last_ts, rows INTEGER, path TEXT, created_at)

jobs(
  id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
  status TEXT NOT NULL,              -- queued|running|succeeded|failed|canceled
  stage TEXT,                        -- fetching_data|validating|running_engine|saving
  attempt INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 2,
  request_json TEXT NOT NULL,        -- 用户提交原文
  config_json TEXT NOT NULL,         -- 规范化后（含默认值、吸附后的日期）
  label TEXT, strategy TEXT, symbol TEXT, period TEXT, start_date TEXT, end_date TEXT, capital REAL,
  snapshot_hash TEXT, market_hash TEXT, compare_key TEXT, benchmark_key TEXT,
  rerun_of TEXT REFERENCES jobs(id), -- 同快照复跑的来源
  engine_name TEXT, engine_version TEXT, app_version TEXT,
  error_code TEXT, error_message TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  worker_id TEXT, heartbeat_at, created_at, started_at, finished_at, deleted_at)
CREATE INDEX jobs_owner_created ON jobs(owner_id, created_at DESC);
CREATE INDEX jobs_status_created ON jobs(status, created_at);

results(
  job_id TEXT PRIMARY KEY REFERENCES jobs(id),
  summary_json TEXT NOT NULL, dir TEXT NOT NULL, size_bytes INTEGER, created_at)

workers(id TEXT PRIMARY KEY, started_at, heartbeat_at, version)

audit_log(id INTEGER PRIMARY KEY, user_id, action, target, detail_json, ip, created_at)
-- action: login|logout|login_denied|job_submit|job_cancel|job_delete|export|upload|upload_delete
```

### 9.3 任务状态机

```mermaid
stateDiagram-v2
  [*] --> queued: 提交
  queued --> running: worker 领取
  queued --> canceled: 用户取消
  running --> succeeded: 完成
  running --> failed: 出错 / 超时
  running --> canceled: 用户取消（终止子进程）
  running --> queued: 中断且 attempt < max_attempts（自动重新入队）
  running --> failed: 中断且已达上限（INTERRUPTED）
  failed --> [*]
  succeeded --> [*]
  canceled --> [*]
```

### 9.4 Worker 行为

1. **启动**：注册 `workers` 行；把 `status='running'` 且 `heartbeat_at` 早于 60 秒前的任务视为中断：`attempt < max_attempts` 则改回 `queued` 并记 warning，否则置 `failed / INTERRUPTED`。
2. **领取**（原子操作）：
   ```sql
   UPDATE jobs SET status='running', worker_id=:w, started_at=:now, heartbeat_at=:now, attempt=attempt+1
   WHERE id = (SELECT id FROM jobs WHERE status='queued' AND deleted_at IS NULL ORDER BY created_at LIMIT 1)
   RETURNING *;
   ```
   无任务时每 1 秒轮询一次。
3. **执行**："取数 → 校验 → 快照"在 `worker` 父进程内完成（复用单例 `OpenQuoteContext` 与令牌桶，每页/每步检查 `cancel_requested` 与总超时）；"引擎运行 → 指标计算 → 写结果"在 `multiprocessing`（`spawn`）子进程中执行，便于隔离内存并在超时或取消时强制终止。父进程每 5 秒写 `heartbeat_at`，并检查 `cancel_requested`。
4. **超时**：`JOB_TIMEOUT_SECONDS`（默认 600）从取数前开始计时。到期时停止等待富途请求或终止引擎子进程，置 `failed / JOB_TIMEOUT`。取消或超时后，已进入 SDK 的同步调用可在自身时限内结束，后续行情页不会继续发起。
5. **写结果**：先写入 `results/{job_id}.tmp/`，完成后原子 `rename` 为 `results/{job_id}/`，再在同一事务中写 `results` 行并置 `succeeded`。
6. **串行**：MVP 只运行 1 个 worker，并发数 1。

### 9.5 限额

| 项 | 默认 | 配置 |
| --- | --- | --- |
| 每用户排队 + 运行中任务 | 3 | `MAX_ACTIVE_JOBS_PER_USER` |
| 全局排队任务 | 20 | `MAX_QUEUED_JOBS` |
| 每用户上传文件数 | 20 | `MAX_UPLOADS_PER_USER` |
| 单个任务超时 | 600 秒 | `JOB_TIMEOUT_SECONDS` |
| 自动重试（仅中断） | 1 次 | `max_attempts=2` |

超限返回 `429 QUEUE_FULL`。

### 9.6 复跑与再发起

| 操作 | 行为 | 行情 |
| --- | --- | --- |
| **打开历史** | 读取该任务已保存的结果文件，不重新计算 | — |
| **复跑**（`POST /jobs/{id}/rerun`） | 用原 `config_json` 新建任务，`rerun_of` 指向原任务 | 若原任务已有 `snapshot_hash`，复用同一份快照（不访问富途）；若原任务在取数前已失败无快照，则按原配置重新取数 |
| **再发起**（前端"以此为模板"） | 把原参数预填到设置表单，用户可修改后提交，按普通提交处理 | 重新解析行情（命中缓存时 `market_hash` 通常相同） |

同一引擎版本下，复跑结果的 `summary` 与 `days` 必须与原结果逐字段相等（确定性测试）。

### 9.7 数据保留与清理

- 用户删除任务：软删除（`deleted_at`），7 天后由 worker 的每日清理任务删除结果目录。
- 快照：无任何未删除任务引用 7 天后删除。旧代缓存同理。
- 上传：用户删除后立即不可用，文件 7 天后清理（已被任务引用的上传数据已固化在快照中，不受影响）。
- `audit_log` 保留 180 天。

---

## 10. 结果格式与导出

### 10.1 结果目录

```text
/data/results/{job_id}/
├── summary.json        # §7.1 摘要 + 元数据（也存入 results.summary_json）
├── overview.json       # 逐日序列：[{date,pnlA,pnlB,delta,dailyPnl,dailyDelta,periodDrawA,periodDrawB,fills}]
├── days/{date}.json    # 当日 bars 与 events（5m）；日线任务为单文件 days/all.json
├── result.json.gz      # 完整结果（导出用）
└── log.txt             # 任务日志
```

### 10.2 完整结果 JSON（`schemaVersion: 1`，原型的超集）

```jsonc
{
  "schemaVersion": 1,
  "source": "富途 · US.SPY · 5 分钟 · 前复权",
  "labelA": "A · 持有相同底仓",           // 普通策略为 "A · 买入持有"
  "labelB": "B · 日内做 T",
  "timeZone": "America/New_York",
  "granularity": "intraday",              // daily | intraday
  "capital": 25000,
  "config": { /* 规范化后的提交参数，键名见 §11.4 */ },
  "compareKey": "…", "benchmarkKey": "…",
  "days": [{
    "date": "2026-04-06",
    "bars": [{"time":"09:35","open":100.0,"high":100.1,"low":99.9,"close":100.05,"volume":12000,
              "position":100,"pnlA":-0.12,"pnlB":-0.12}],
    "events": [{"kind":"fill","side":"BUY","barIndex":0,"ts":"2026-04-06T09:35:00-04:00",
                "price":100.02,"quantity":100,"orderId":1,"fee":1.0,
                "reasonCode":"BASE_POSITION","reason":"建两组共用的底仓，按区间首根开盘模拟成交。"}]
  }],
  "summary": { /* §7.1 */ },
  "meta": {
    "jobId": "01J…", "appVersion": "0.1.0", "createdAt": "…",
    "engine": {"name": "nautilus|reference", "version": "…"},
    "data": {"source": "futu|upload", "symbol": "US.SPY", "period": "5m", "adjustment": "qfq",
             "snapshotHash": "…", "marketHash": "…", "warmupBars": 0},
    "warnings": []
  }
}
```

导出的 JSON 必须能被原型的 `parseResult` 读入（作为前向兼容测试）。**命名约定**：为兼容原型，结果文件与结果读取接口（`summary`、`overview`、`days/{date}`、`export/result.json`）采用原型一致的 `camelCase`；其余控制面 REST 接口（认证、策略、上传、任务管理）统一采用 `snake_case`。

### 10.3 成交 CSV

- UTF-8 带 BOM，CRLF，所有字段加双引号；以 `= + - @ \t \r` 开头的字符串前加 `'`，防 CSV 公式注入（同原型 `csvCell`）。
- 列：`date,time,side,price,quantity,order_id,fee,realized_pnl,reason`（与原型一致），追加 `reason_code`。
- 只导出 `fill` 事件。文件名：`backtest-{job_id}-trades.csv`。

---

## 11. REST API

### 11.1 通用约定

- 前缀 `/api`，JSON（UTF-8），时间 ISO 8601。
- 认证：会话 Cookie `bt_session`。未登录 → `401 UNAUTHENTICATED`。
- 所有改变状态的请求（POST/PUT/PATCH/DELETE）必须带 `X-Requested-With: backtest`，且 `Origin` 等于 `PUBLIC_URL`，否则 `403 CSRF_REJECTED`。
- **越权访问**他人的任务、结果、上传、导出，一律返回 `404 NOT_FOUND`（不暴露资源是否存在）。
- 错误体：
  ```json
  {"error": {"code": "VALIDATION_ERROR", "message": "短均线周期必须小于长均线周期。", "details": {"field": "strategy.params.fast"}}}
  ```
- 列表分页：`?cursor=&limit=`（默认 20，最大 100），返回 `{items, next_cursor}`。
- OpenAPI 文档仅在 `APP_ENV=dev` 时开放 `/api/docs`。

### 11.2 端点清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/auth/login?next=/…` | 跳转 YPASS 授权；`next` 只接受站内相对路径 |
| GET | `/api/auth/callback` | OIDC 回调，建立会话后 302 到 `next` |
| POST | `/api/auth/logout` | 删除会话，返回 `{redirect}`（YPASS `end_session_endpoint`） |
| GET | `/api/me` | 当前用户 `{id, username, display_name, role}` |
| GET | `/api/strategies` | 内置策略列表与参数 schema（驱动前端表单） |
| GET | `/api/symbols/{code}` | 校验富途代码，返回名称、类型、上市日期 |
| POST | `/api/uploads` | multipart：`file` + 元数据字段（§5.8），返回上传摘要 |
| GET | `/api/uploads` | 本人上传列表 |
| DELETE | `/api/uploads/{id}` | 删除上传 |
| POST | `/api/jobs` | 提交回测（§11.4），返回 `202 {id, status, queue_position}` |
| GET | `/api/jobs` | 本人任务列表，`?status=` 过滤；含摘要字段 |
| GET | `/api/jobs/{id}` | 状态、阶段、排队位置、错误、规范化配置、摘要 |
| POST | `/api/jobs/{id}/cancel` | 取消排队或运行中的任务 |
| POST | `/api/jobs/{id}/rerun` | 同快照复跑，返回新任务 |
| DELETE | `/api/jobs/{id}` | 软删除（运行中需先取消） |
| GET | `/api/jobs/{id}/summary` | `summary.json` |
| GET | `/api/jobs/{id}/overview` | `overview.json` |
| GET | `/api/jobs/{id}/days/{date}` | 返回 `{date, granularity, focusIndex, bars, events}`。5m 为当日全部 bars 与 events；1d 为所选日前后各至多 15 根 K 线、窗口内成交事件及所选日全部事件 |
| GET | `/api/jobs/{id}/export/trades.csv` | 成交 CSV |
| GET | `/api/jobs/{id}/export/result.json` | 完整结果（gzip 传输） |
| GET | `/api/compare?a={id}&b={id}` | 兼容性判定 `{overlay: bool, delta_overlay: bool, reason}` + 参考结果的逐日序列 |
| GET | `/api/health` | 存活/就绪：DB、worker 心跳（< 30 秒）、OpenD 连通（缓存 60 秒） |
| GET | `/api/admin/futu` | 仅 admin：OpenD 状态、历史 K 线额度已用/剩余 |

### 11.3 状态码与错误码

| HTTP | code | 场景 |
| --- | --- | --- |
| 400 | `BAD_REQUEST` | 请求格式错误 |
| 401 | `UNAUTHENTICATED` | 未登录或会话过期 |
| 403 | `NOT_ALLOWED` | 已认证但不在准入名单 |
| 403 | `CSRF_REJECTED` | 缺少请求头或 Origin 不符 |
| 404 | `NOT_FOUND` | 不存在或不属于本人 |
| 409 | `JOB_NOT_FINISHED` | 结果未就绪时请求结果/导出 |
| 413 | `FILE_TOO_LARGE` | 上传超限 |
| 422 | `VALIDATION_ERROR` | 参数校验失败 |
| 429 | `QUEUE_FULL` | 超出任务或上传限额 |

任务失败时 `jobs.error_code`：`DATA_INSUFFICIENT`、`DATA_SOURCE_UNAVAILABLE`、`FUTU_PERMISSION_DENIED`、`FUTU_QUOTA_EXCEEDED`、`INSUFFICIENT_CAPITAL`、`JOB_TIMEOUT`、`INTERRUPTED`、`ENGINE_ERROR`、`INTERNAL`。前端为每个代码提供中文说明与建议操作（附录 C）。

### 11.4 提交回测请求体

```jsonc
{
  "label": "SPY 做 T 基线",                      // 可选，≤ 48 字
  "data": {"source": "futu", "symbol": "US.SPY", "period": "5m", "adjustment": "qfq"},
  // 或 {"source": "upload", "upload_id": "01J…"}（period/adjustment 取自上传元数据）
  "start": "2026-04-06",
  "end": "2026-05-01",
  "capital": 25000,
  "fee_bps": 1,
  "slippage_bps": 2,
  "strategy": {
    "id": "intraday_t",                           // buy_hold | sma_cross | intraday_t
    "params": {"base_shares": 100, "order_shares": 100, "max_shares": 200,
               "entry_cents": 6, "target_cents": 13, "cost_cents": 0, "fill_rule": "through"}
    // sma_cross: {"fast":10,"slow":30,"allocation_pct":100,"stop_loss_pct":0,"take_profit_pct":0}
    // buy_hold:  {}
  }
}
```

- 未提供的参数取默认值；不适用的参数（如 `buy_hold` 的止损）传入时返回 `VALIDATION_ERROR`，防止误解。
- 服务端校验后写入 `config_json`（含吸附后的日期与全部默认值）。

### 11.5 任务查询响应示例

```json
{
  "id": "01JABC…", "status": "running", "stage": "running_engine", "queue_position": null,
  "label": "SPY 做 T 基线", "created_at": "…", "started_at": "…", "finished_at": null,
  "config": { "…": "…" },
  "error": null,
  "summary": null
}
```

---

## 12. 身份认证与安全

### 12.1 YPASS 接入（OIDC）

- 在 YPAGE `/oidc` 注册客户端：回调 `https://{域名}/api/auth/callback`；登出后跳转 `https://{域名}/`；认证方式 `client_secret_post`（默认）；可开启"跳过授权确认"。参见 [YPASS 接入指南](../YPAGE/docs/oidc-integration-guide.md)。
- Authlib 注册：
  ```python
  oauth.register(
      name="ypass",
      server_metadata_url=f"{OIDC_ISSUER}/.well-known/openid-configuration",
      client_id=OIDC_CLIENT_ID, client_secret=OIDC_CLIENT_SECRET,
      client_kwargs={"scope": "openid profile email groups",
                     "token_endpoint_auth_method": "client_secret_post",
                     "code_challenge_method": "S256"},
  )
  ```
- 授权请求携带 `state`、`nonce` 与 PKCE；OIDC 临时状态存放在 Starlette `SessionMiddleware` 的签名 Cookie `bt_oidc` 中（`max_age=600`，仅用于登录往返）。
- 回调：校验 ID Token（`iss`、`aud`、`exp`、`nonce`、签名），取 `sub`、`preferred_username`、`name`、`email`、`groups`。不申请 `offline_access`，不保存 access token。

### 12.2 准入名单

配置文件 `ALLOWLIST_FILE`（YAML，挂载只读），每次登录时读取：

```yaml
issuer: https://pass.example.com
allowed_groups: [backtest]          # 满足任一组即可进入（可为空）
users:                              # 按 sub 显式授权（可为空）
  - sub: 2f1c…-uuid
    note: alice
admins:                             # 可访问 /api/admin/*
  - sub: 2f1c…-uuid
```

- 用户以 `(issuer, sub)` 唯一绑定；`issuer` 不匹配直接拒绝。
- 不在名单内：返回 403 页面，显示其 `sub` 和用户名，方便管理员添加；记 `audit_log(login_denied)`。

### 12.3 会话

- 登录成功后生成 32 字节随机令牌，Cookie `bt_session`：`HttpOnly; Secure; SameSite=Lax; Path=/`。数据库只保存其 SHA-256。
- 空闲过期 8 小时，绝对过期 24 小时（过期后经 YPASS 单点登录可无感重新登录；也让 YPASS 侧禁用的账号最迟 24 小时失效）。
- 每次登录轮换会话；登出删除会话行并清除 Cookie，再跳转 `end_session_endpoint?id_token_hint=…&post_logout_redirect_uri=…&client_id=…`。

### 12.4 Web 安全

- CSRF：SameSite=Lax + 自定义请求头 + Origin 校验（§11.1）。
- 安全响应头（Caddy 设置）：`Strict-Transport-Security: max-age=31536000`；`Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'`；`X-Content-Type-Options: nosniff`；`Referrer-Policy: same-origin`。
- 上传：限制大小与类型，只解析不执行；文件名不进入文件路径（使用 ULID）。
- 所有资源查询都必须带 `owner_id = current_user.id` 条件，统一在仓储层实现，禁止在路由里手写。
- 前端渲染 `reason` 等文本只用文本节点（React 默认转义），禁止 `dangerouslySetInnerHTML`。
- 凭据（`OIDC_CLIENT_SECRET`、`SESSION_SECRET`）只来自环境变量或 Docker secrets，不入库、不写日志。

---

## 13. 前端规范

### 13.1 页面与路由

单页工作台，布局沿用原型：左侧"回测设置"，右侧依次为指标卡、回测表现、交易复盘、实验对比/历史。

| 路由 | 内容 |
| --- | --- |
| `/` | 工作台；无选中结果时显示最近一次成功结果 |
| `/?run={jobId}&day={date}&event={orderId}` | 深链接到某结果、某日、某事件（仅本人可打开） |
| `/login-denied` | 未授权提示页（显示 sub） |

全局：顶栏显示用户名与"退出"；所有时间注明"美东时间"。

### 13.2 回测设置

| 分组 | 字段 |
| --- | --- |
| 行情 | 数据源（富途 / 我的上传）；富途：代码（失焦时调用 `/api/symbols` 校验）、周期（日线/5 分钟）、复权（前复权/不复权）；上传：选择已上传文件 + "上传 CSV"（弹窗填写 §5.8 元数据）+ "CSV 示例"下载；开始/结束日期 |
| 策略 | 策略选择 + 描述；参数字段由 `/api/strategies` 的 schema 动态生成（标签、默认值、范围、步长与 §6 一致）；做 T 显示"限价成交模型"下拉 |
| 资金与执行 | 初始资金；单次投入（仅 `sma_cross`）；折叠区：费率 bp、市价滑点 bp、止损%、止盈%（仅 `sma_cross`） |
| 提交 | "运行回测"按钮；提交中禁用 |

- 选择做 T 时周期自动切到 5 分钟并锁定；切回其他策略不强制改周期。
- 前端用 zod 做即时校验（文案同后端），后端返回的 `VALIDATION_ERROR` 定位到对应字段。
- 策略参数在切换策略时按策略保留草稿（同原型）。

### 13.3 任务状态

- 提交后显示状态条：排队（第 N 位）→ 取数 → 运行 → 保存 → 完成/失败。
- 每 1.5 秒轮询 `GET /api/jobs/{id}`，直到终态；页面不可见时暂停轮询。
- 失败时显示错误码对应的中文说明、建议操作，以及"重试"（复跑）按钮。

### 13.4 指标卡（同原型四张卡）

1. 策略净盈亏（副标题：净收益 %）
2. 相对基准（副标题：策略减基准 · 基准净盈亏）
3. 策略最大回撤 %（副标题：策略金额 · 基准金额）
4. 已平交易 / 胜率（副标题：峰值持股）

另在下方小字显示：总费用、期末未平仓、数据口径（来源 · 周期 · 复权 · 时段）、`meta.warnings`。

### 13.5 回测表现（概览图）

- Lightweight Charts 折线图，横轴为交易日。
- 三种视图：累计盈亏（A 蓝、B 绿）、相对基准（`delta` 单线）、回撤（A、B 的 `-periodDraw`，百分比轴）。
- 若设置了参考结果：金色虚线叠加参考结果的 B 线（相对基准视图受 `benchmarkKey` 限制）。
- 点击图表选中交易日；当前选中日用竖线 + 高亮区标识。
- 下方：交易日下拉框、"查看策略最亏日"、"最近一次成交"按钮、当日策略净盈亏。

### 13.6 交易复盘

- **主图（pane 0）**：K 线（5m 为当日全部 K 线；日线为所选日前后各 15 根），成交标记（买绿色向上箭头在 K 线下方，卖红色向下箭头在上方），选中事件放大高亮。
- **副图（pane 1）**：策略持股阶梯线。
- **时区处理**：Lightweight Charts 按 UTC 显示时间，传入前把 `ts_close` 转换为"ET 墙钟当作 UTC"的时间戳，横轴标签即为 ET 时间。
- **订单事件表**：时间、事件、方向、价格、股数；筛选：全部/成交/撤单。点击行 → 选中该事件，时间轴移动到对应 K 线，图表滚动使其可见并高亮标记。
- **详情面板**：事件标题（事件·方向·订单号）、原因、委托/成交价、数量、费用、本次平仓净盈亏、行情时间、收盘价、策略持股、本根高低区间。
- **回放**（仅 5m 且当日 ≥ 2 根）：播放/暂停按钮、时间轴滑块、当前时刻。播放每 155 毫秒前进一根（可选 1×/2×/4×）。回放中：光标之后的 K 线遮暗或不显示，持仓线只画到光标处，`barIndex > 光标` 的标记隐藏、事件表行置灰。拖动滑块即进入回放视图；点击图表或事件退出回放视图。
- **进入某日时的默认选中**：当日最后一个成交事件；没有则选中当日最后一根 K 线。打开结果时默认进入"最近一次成交"所在日，没有成交则进入最亏日。
- 当日附加信息：相对基准当日变化、成交次数。

### 13.7 实验对比与历史

- 历史表（分页，最新在前）：标签/策略、标的·周期、区间、状态、净盈亏、净收益、最大回撤、已平交易、创建时间、操作。
- 操作：打开、叠加/取消叠加（不兼容时按钮禁用并提示原因）、以此为模板、复跑、取消（进行中）、删除（二次确认）。
- 当前结果区域提供"导出成交 CSV""导出结果 JSON"按钮。
- 叠加时显示文字对比："#当前 +$x · #参考 +$y · 策略期末净盈亏相差 +$z"。

### 13.8 性能

- 打开结果：并行加载 `summary` + `overview`；选中交易日后才加载 `days/{date}`。TanStack Query 缓存已加载的日数据（结果不可变，`staleTime: Infinity`）。
- 图表实例复用，切换日期只 `setData`，不重建。
- 目标：结果首屏（指标 + 概览）≤ 2 秒；切换交易日 ≤ 500 毫秒（局域网环境）。

### 13.9 视觉与可访问性

- 沿用原型深色配色（`--mint`、`--red`、A 蓝 `#94acf4`、B 绿 `#69e6bb`、参考金 `#f0c984`）。
- 盈利绿、亏损红（与原型一致），数字使用等宽数字字体。
- 控件可键盘操作，图表提供 `aria-label`，状态消息使用 `role="status"`。
- 最小支持宽度 1280px（桌面优先），不要求移动端。

---

## 14. 部署与运维

### 14.1 Compose 拓扑

```yaml
# deploy/compose.yaml（示意）
services:
  web:
    image: caddy:2
    ports: ["443:443", "80:80"]
    volumes: [./Caddyfile:/etc/caddy/Caddyfile:ro, web-dist:/srv:ro, caddy-data:/data]
    depends_on: [api]
  api:
    image: backtest-backend:${APP_VERSION}
    command: uvicorn backtest.api.main:app --host 0.0.0.0 --port 8000 --proxy-headers
    env_file: .env
    volumes: [backtest-data:/data, ./allowlist.yaml:/config/allowlist.yaml:ro]
    healthcheck: {test: ["CMD", "curl", "-fs", "http://localhost:8000/api/health"]}
  worker:
    image: backtest-backend:${APP_VERSION}
    command: python -m backtest.jobs.worker
    env_file: .env
    volumes: [backtest-data:/data]
    stop_grace_period: 30s
  opend:                               # 可选：未复用 WorkBench OpenD 时启用
    profiles: ["opend"]
    build: ../../workbench/futu-opend  # 复用其 Dockerfile（OpenD 10.9.6908）
    expose: ["11111"]                  # 不发布到宿主机
    ports: ["127.0.0.1:22222:22222"]   # Telnet 仅本机，用于首次验证码
volumes: {backtest-data: {}, caddy-data: {}, web-dist: {}}
```

- 前端在 CI 或构建阶段产出静态文件，由镜像或卷提供给 Caddy。
- 若主机已有统一反向代理，则去掉 `web` 服务的端口映射，由现有代理转发到 Caddy 或直接转发到 `api` + 静态目录。
- **OpenD 复用**：如复用 WorkBench 的 OpenD，需把 `api`/`worker` 接入其 Docker 网络，`FUTU_OPEND_HOST` 指向其服务名。注意额度与连接与 WorkBench 共享。

### 14.2 OpenD 运维

- 版本固定 10.9.6908（与 WorkBench 一致，保留自动登录能力），`futu-api` SDK 选兼容版本。
- 首次登录或换设备时可能要求短信/设备验证：`telnet 127.0.0.1 22222` 按提示输入。
- 11111 为明文协议，只在 Docker 私网暴露。
- `/api/health` 中的 OpenD 状态异常时，前端提交页提示"富途行情暂不可用，可使用 CSV"。

### 14.3 环境变量

| 变量 | 说明 | 示例/默认 |
| --- | --- | --- |
| `APP_ENV` | `prod` / `dev` | `prod` |
| `PUBLIC_URL` | 站点外部地址 | `https://backtest.example.com` |
| `DATA_DIR` | 数据根目录 | `/data` |
| `SESSION_SECRET` | 签名 `bt_oidc` Cookie，≥ 32 字节随机 | — |
| `OIDC_ISSUER` / `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | YPASS 凭据 | — |
| `ALLOWLIST_FILE` | 准入名单 | `/config/allowlist.yaml` |
| `FUTU_OPEND_HOST` / `FUTU_OPEND_PORT` | OpenD 地址 | `opend` / `11111` |
| `FUTU_RATE_LIMIT_PER_30S` | 历史 K 线限频 | `50` |
| `JOB_TIMEOUT_SECONDS` | 任务超时 | `600` |
| `MAX_ACTIVE_JOBS_PER_USER` / `MAX_QUEUED_JOBS` / `MAX_UPLOADS_PER_USER` | 限额 | `3` / `20` / `20` |
| `MAX_RANGE_5M_DAYS` / `MAX_RANGE_1D_DAYS` | 区间上限 | `366` / `7300` |
| `ENGINE` | `nautilus` / `reference` | `nautilus`（ADR 0001） |
| `LOG_LEVEL` | 日志级别 | `INFO` |

### 14.4 备份与恢复

- `deploy/scripts/backup.sh` 每日由宿主机 cron 执行：`sqlite3 /data/app.db ".backup '/backup/app-YYYYMMDD.db'"`，然后 `rsync` 同步 `results/ snapshots/ uploads/`（缓存可重建，不备份）。保留 14 天。
- `restore.md`：停止 `api`/`worker` → 恢复数据库与目录并清空缓存 → 启动 → 抽查 3 个历史结果能打开、1 个能复跑，并用旧缓存区间提交一个新富途任务。
- 第 5 步必须完成一次恢复演练。

### 14.5 日志与监控

- 所有服务输出 JSON 结构化日志到 stdout（字段：`ts, level, msg, user_id, job_id, request_id`）。
- 每个任务的日志另写 `results/{job_id}/log.txt`（失败任务写入 `failed/{job_id}.log`）。
- `/api/health` 供 Docker healthcheck 与外部监控探测；worker 心跳超过 30 秒视为不健康。

---

## 15. 测试策略

### 15.1 测试层次

| 层 | 工具 | 范围 |
| --- | --- | --- |
| 引擎 golden | pytest | 原型样本 × 配置矩阵，逐笔对齐原型输出 |
| 规则场景 | pytest | 手工构造的 3–10 根 K 线，每条规则一例（§15.3） |
| 指标 | pytest | 由 bars/events 重算 summary；回撤、胜率边界 |
| 数据 | pytest + 录制的富途响应 | 时间转换、夏令时、提早收市、缺口分类、分页、前复权失效、CSV 校验 |
| API | pytest + httpx + 模拟 OIDC 提供方 | 认证、准入、越权 404、CSRF、限额、状态机、导出 |
| Worker | pytest | 领取原子性、超时、取消、中断恢复、原子写结果 |
| 确定性 | pytest | 同快照运行两次，结果字节一致 |
| 前端单元 | vitest | 表单校验、格式化、回放过滤逻辑、兼容判定展示 |
| 端到端 | Playwright | 登录（模拟 IdP）→ 提交 → 结果 → 复盘 → 叠加 → 导出 |
| 真实环境冒烟 | 手工脚本 | 真实 OpenD + SPY（第 2、5 步） |

### 15.2 Golden 用例生成与比对

**生成**：`tools/prototype-golden/extract.mjs`

1. 读取 `docs/prototype/backtest-workbench.html`，截取 `<script>` 中从 `'use strict'` 到 `const palette` 之前的纯计算部分（行情生成、CSV 解析、指标、`simulate*`、`runBacktest`、`summarize`），在 Node `vm` 中执行，不需要 DOM。
2. 导出样本：`daily.csv`（210 个交易日）、`intraday.csv`（20 个交易日 × 79 根，含原型的 `09:30` 开盘根）。注：引擎 golden 测试直接由样本构造 `Snapshot` 传入 `Engine.run()`（绕过富途/CSV 的 78 根 RTH 网格校验），以精确对齐原型。
3. 按下表矩阵运行 `runBacktest` + `summarize`，输出 `expected/{case}.json`。

| 用例 | 数据 | 策略与参数 |
| --- | --- | --- |
| G01 | daily | `buy_hold` 默认 |
| G02 | daily | `sma_cross` 10/30，默认资金与费用 |
| G03 | daily | `sma_cross` 10/30，SL 3%、TP 6% |
| G04 | daily | `sma_cross` 5/20，投入 50% |
| G05 | daily | `sma_cross` 10/30，起始日为第 60 个交易日（验证预热） |
| G06 | daily | `sma_cross` 10/30，费率 0、滑点 0 |
| G07 | daily | `sma_cross`，资金 50（信号出现时买不起一股，无委托；信号时可买、开盘跳空后买不起的撤单另测） |
| G08 | intraday | `intraday_t` 默认（`through`） |
| G09 | intraday | `intraday_t`，`touch` |
| G10 | intraday | `intraday_t`，`cost_cents=1` |
| G11 | intraday | `intraday_t`，`base_shares=0` |
| G12 | intraday | `intraday_t`，`max_shares=base_shares`（`size=0`，只持底仓） |
| G13 | intraday | `intraday_t`，资金只够底仓 + 少量（现金限制加仓） |
| G14 | intraday | `sma_cross` 10/30（5 分钟、跨日均线） |
| G15 | intraday | `buy_hold` |
| G16 | intraday | `intraday_t`，资金不足买底仓 → 期望 `INSUFFICIENT_CAPITAL` |

**比对规则**

- 事件按顺序逐条比较：`kind`、`side`、`barIndex`、`quantity` 完全相等；`price`、`fee`、`realizedPnl` 绝对误差 ≤ 1e-6。`orderId` 与 `reason` 文本不比较（`reasonCode` 由参考引擎映射校验）。
- 每根 K 线：`position` 相等；`pnlA`、`pnlB` 绝对误差 ≤ 1e-6。
- 摘要：`closed`、`wins`、`maxPosition` 相等；回撤金额误差 ≤ 1e-6、百分比误差 ≤ 1e-9。
- 参考引擎必须 100% 通过；NautilusTrader 引擎按 §8.4 决策门评估。

### 15.3 规则场景用例（手工构造）

| 编号 | 规则 | 预期 |
| --- | --- | --- |
| S01 | 金叉在第 k 根收盘出现 | 第 k 根有 `submit`，第 k+1 根开盘 `fill`，价格 = `open × (1+slip)` |
| S02 | 金叉出现在区间最后一根 | 不挂单 |
| S03 | 预热区间内出现金叉 | 预热区间不交易；区间首根的交叉判断使用预热的前值 |
| S04 | 开盘跳空低于止损价 | 按开盘价（再减滑点）出场 |
| S05 | 同根 low ≤ stop 且 high ≥ target | 按止损价出场，原因"止损优先" |
| S06 | 止损后同根收盘再金叉 | 同根先出场后挂新买单 |
| S07 | 做 T 买单挂出后第 1/2/3 根未成交 | 第 3 根记 `cancel` |
| S08 | 做 T `through`：low 恰好等于限价 | 不成交；`touch` 时成交 |
| S09 | 做 T 跳空开盘低于买入限价 | 按限价成交（不按开盘价） |
| S10 | 做 T 买单成交同根 high ≥ 止盈价 | 卖单本根不撮合，下一根才可能成交 |
| S11 | 做 T 尾盘有工作卖单与附加仓位 | 最后一根记 `cancel`，并按 `close × (1−slip)` 卖出附加仓位 |
| S12 | 做 T 倒数第二根 | 不挂新买单 |
| S13 | 限价取整 0.5 分边界（如 100.005） | 取整为 100.01（非银行家舍入） |
| S14 | 提早收市日（42 根） | 做 T 尾盘逻辑在 13:00 那根触发 |
| S15 | 夏令时切换周 | `ts_close` 的 UTC 偏移正确（−04:00 / −05:00） |

---

## 16. 里程碑、任务清单与验收

> 估时按 1 名全栈工程师计算，第 2 步可与第 1 步并行。总计约 5–6 周（串行），并行约 4–5 周。

### 第 0 步 · 工程骨架（1 天）

**任务**
- [x] 按 §4.1 建立目录；初始化 uv、pnpm、ruff、pyright、eslint、prettier、pre-commit、CI。
- [x] 锁定 NautilusTrader、futu-api（与 OpenD 10.9.x 兼容）、Lightweight Charts 5.x 等精确版本（见 [ADR 0000](./docs/adr/0000-dependency-baseline.md)）。
- [x] `config.py`、日志、`/api/health` 实现；`deploy/compose.yaml` 骨架可 `docker compose up`。
- [x] 原型已复制到 `docs/prototype/`，加入 `.gitattributes` 防止换行被改写。

**验收**
- [x] CI 全绿；`docker compose up` 后 `/api/health` 返回 200。

### 第 1 步 · 回测规则与引擎（5 天，含决策门）

**任务**
- [x] `tools/prototype-golden/extract.mjs` 生成样本与 G01–G16 期望结果，提交入库。
- [x] 实现 `engine/base.py` 接口与数据类、`strategies/` 参数 schema 与校验。
- [x] 实现参考引擎（§8.2），通过全部 golden 与 S01–S13。
- [x] 实现 `results/metrics.py`、`results/builder.py`，输出 §10.2 结果 JSON；验证可被原型 `parseResult` 读入。
- [x] NautilusTrader 适配时间盒（≤ 4 天）：逐项验证 N1–N7，跑 golden。
- [x] 撰写 `docs/adr/0001-engine-choice.md`，记录结论与逐笔差异。

**验收**
- [x] 参考引擎 G01–G16、S01–S13 全部通过，`engine/` + `results/` 覆盖率 ≥ 90%（实测 98.71%）。
- [x] 双均线：收盘判断、下一根开盘成交，预热只用于指标（S01–S03、G05）。
- [x] 做 T：触价与穿价、第三根未成交撤单、按限价成交、尾盘撤单并恢复底仓（S07–S12、G08–G13）。
- [x] 费用、持仓、止盈止损同根止损优先、逐笔盈亏与原型一致（S04–S06、G03）。
- [x] ADR 0001 已合并，`ENGINE` 默认值确定为 `nautilus`。

### 第 2 步 · 富途行情（4 天，可与第 1 步并行）

**任务**
- [x] `futu_client.py`：分页、限频、额度查询、错误映射、重连、符号查询锁与 5 分钟缓存。
- [ ] 用真实账户实测并记录：5 分钟 `time_key` 语义、是否含 09:30 根、5 分钟历史最早可取日期、日线最早可取日期、额度消耗规则、多人共用许可结论（待在线 OpenD 实测）。
- [x] `calendar.py` 与完整性校验（§5.3）；`cache.py`（§5.5，含前复权失效检测）；`snapshot.py`（§5.6）。
- [x] `csv_import.py`（§5.8），与富途数据共用同一套校验。
- [ ] 录制真实响应作为测试夹具（脱敏）（当前 `spy_5m_page.json` 为离线合成夹具）。

**验收**
- [ ] SPY 日线与 5 分钟线能取到所需区间（S14、S15 及夏令时/提早收市离线单测已通过；真实 OpenD 拉取待实测）。
- [x] 人为制造缺失时能正确分类并提示（§5.3 表格每一行有测试）。
- [x] 同一快照重复运行，结果字节一致；缓存命中时不访问 OpenD（日志可证）。
- [ ] 实测结论写入 §18 并关闭对应待确认项。

### 第 3 步 · 登录、任务与历史（5 天）

**任务**
- [ ] YPASS 客户端注册（测试回调）（`auth/` 登录/回调/会话/登出/准入名单已实现并通过模拟 OIDC 测试；真实 YPAGE 客户端注册待部署配置）。
- [x] Alembic 迁移与 §9.2 全部表。
- [x] `jobs/`：提交校验、领取、子进程执行、心跳、超时、取消、中断恢复、限额、复跑、软删除与定期清理。
- [x] §11.2 全部端点；OpenAPI → TS 类型生成。
- [x] 审计日志。

**验收**
- [x] 两个用户分别登录并同时提交，任务依次处理，刷新后各自找回结果（模拟 OIDC 集成测试通过）。
- [x] 交叉访问他人任务详情、结果切片、上传、导出均返回 404；缺少 CSRF 头返回 403。
- [x] 不在名单的用户看到 403 页面且显示其 `sub`。
- [x] 运行中 worker 重启：任务自动重新入队并完成；第二次中断后标记 `INTERRUPTED`。
- [x] 超时与取消可终止子进程；失败任务可查看原因并复跑。
- [x] 复跑结果与原结果逐字段一致。

### 第 4 步 · 网页与复盘（8 天）

**任务**
- [x] 应用框架、路由与深链接（`/?run=&day=&event=`、`/login-denied`）、登录态、顶栏、错误处理、API 客户端。
- [x] 回测设置（§13.2）与 CSV 上传管理；任务状态与附录 C 失败引导（§13.3）。
- [x] 指标卡与元信息/warnings 条、概览图与三视图叠加（§13.4–13.5）。
- [x] 交易复盘：K 线、标记、持仓阶梯线 pane、事件筛选表、详情、倍速回放（§13.6）。
- [x] 历史分页、叠加/取消叠加、模板、复跑、取消、删除、CSV/JSON 导出（§13.7）。
- [x] Playwright 端到端用例。

**验收**
- [x] 从设置到运行、对比、复盘、导出全流程走通（Playwright 端到端用例通过）。
- [x] 点击成交能定位到对应 K 线并高亮；回放时只显示光标及之前的 K 线、持仓与事件。
- [x] 页面显示的指标与导出 JSON 中 `summary` 完全一致（同一份后端结果）。
- [x] 不兼容结果的叠加按钮禁用并说明原因；相对基准视图的 `benchmarkKey` 限制生效。
- [ ] 满足 §13.8 性能目标（1 年 5 分钟结果；已提供 `backend/tests/perf_budgets.py`，待局域网环境实测验收）。

### 第 5 步 · 部署与试用（3 天）

**任务**
- [ ] 正式域名 HTTPS、YPASS 正式回调与登出地址、准入名单（本机 Compose 与 `allowlist.example.yaml` 骨架已就绪）。
- [ ] OpenD 接入（复用或独立）、持久化卷、备份 cron、恢复演练（`compose.workbench-opend.yaml`、`backup.sh`、`restore.md` 已就绪，待宿主机部署与演练）。
- [ ] 真实用户试用，收集问题清单。

**验收**
- [ ] 1–5 人通过同一网址使用；5 个会话同时提交 1 年 5 分钟任务，全部在 5 分钟内完成。
- [ ] 单任务性能：1 年 5 分钟单标的（缓存命中）端到端 ≤ 60 秒；20 年日线 ≤ 30 秒。
- [ ] 重启全部容器后历史、快照、复跑可用；完成一次备份恢复演练。
- [ ] 确认富途账号权限和历史额度足以支撑试用，并写入运维记录。

---

## 17. 风险登记

| 编号 | 风险 | 影响 | 可能性 | 应对 |
| --- | --- | --- | --- | --- |
| R1 | NautilusTrader 默认撮合与原型语义不一致（§8.3 N1–N5） | 高 | 高 | 时间盒 + 决策门；参考引擎兜底 |
| R2 | 富途账号无美股 5 分钟历史权限或深度不足 | 高 | 中 | 第 2 步首日实测；不足时缩短 `MAX_RANGE_5M_DAYS` 或以 CSV 补充 |
| R3 | 富途行情许可不允许多人共用 | 高 | 中 | 第 2 步书面确认；不允许时限制为账号持有人使用或改用 CSV |
| R4 | 历史 K 线额度与 WorkBench 共享被耗尽 | 中 | 中 | 额度监控；缓存优先；必要时使用独立账号 |
| R5 | OpenD 登录需验证码导致无人值守中断 | 中 | 中 | 健康检查告警；运维手册写明 Telnet 处理步骤 |
| R6 | 前复权口径随新除权变化导致缓存不一致 | 中 | 中 | §5.5 失效检测 + 快照固化 |
| R7 | OpenD 10.10 移除账密配置，升级受阻 | 低 | 中 | 固定 10.9.6908，与 WorkBench 同步评估升级 |
| R8 | 5 分钟长区间结果过大导致前端卡顿 | 中 | 低 | 按日切片加载；区间上限 |
| R9 | SQLite 并发写冲突 | 低 | 低 | WAL + busy_timeout + 单 worker |

---

## 18. 待确认事项

| 编号 | 问题 | 负责人 | 截止 | 结论 |
| --- | --- | --- | --- | --- |
| Q1 | 富途账号的美股行情权限、5 分钟历史最早日期、历史 K 线额度 | 产品/账号持有人 | 第 2 步首日 | 待真实 OpenD 账号实测 |
| Q2 | 富途行情是否允许 1–5 人共用 | 账号持有人 | 第 2 步结束 | 待书面确认 |
| Q3 | 复用 WorkBench 的 OpenD，还是独立部署 | 运维 | 第 3 步前 | 两种方式均已提供 Compose 配置（`compose.workbench-opend.yaml` 与 `opend` profile），待部署时定案 |
| Q4 | 正式域名与证书方式（Caddy 自动签发 / 已有反代） | 运维 | 第 5 步前 | 待生产环境确定 |
| Q5 | 准入方式：YPASS 组 `backtest`，还是逐个 `sub` | 产品 | 第 3 步前 | 代码同时支持组与 `sub`（`allowlist.yaml`），待生产名单定案 |
| Q6 | 默认复权口径 `qfq` 是否接受 | 产品 | 第 2 步前 | 已按 `qfq` 为默认实现（可选 `none`），待产品终审确认 |
| Q7 | 引擎决策门结论（ADR 0001） | 开发 | 第 1 步结束 | 已定案：采用 NautilusTrader 1.231.0 为默认引擎（`ENGINE=nautilus`），保留参考引擎对照（见 [ADR 0001](./docs/adr/0001-engine-choice.md)） |

---

## 19. 附录

### 附录 A · 策略参数 schema（`GET /api/strategies` 返回示例节选）

```json
[{
  "id": "sma_cross", "name": "双均线交叉", "periods": ["1d", "5m"],
  "description": "短均线上穿长均线时买入，下穿时卖出。信号在收盘判断，下一根开盘执行。",
  "params": [
    {"key": "fast", "label": "短均线", "type": "integer", "default": 10, "min": 1, "max": 499, "step": 1},
    {"key": "slow", "label": "长均线", "type": "integer", "default": 30, "min": 2, "max": 500, "step": 1},
    {"key": "allocation_pct", "label": "单次投入（可用现金 %）", "type": "number", "default": 100, "min": 1, "max": 100, "step": 0.1},
    {"key": "stop_loss_pct", "label": "止损（%，0 关闭）", "type": "number", "default": 0, "min": 0, "max": 99, "step": 0.1},
    {"key": "take_profit_pct", "label": "止盈（%，0 关闭）", "type": "number", "default": 0, "min": 0, "max": 500, "step": 0.1}
  ],
  "rules": [{"expr": "fast < slow", "message": "短均线周期必须小于长均线周期。"}]
}]
```

### 附录 B · `reasonCode` 列表

| code | 场景 |
| --- | --- |
| `HOLD_ENTRY` | 买入持有首根建仓 |
| `SIGNAL_ENTRY` / `SIGNAL_EXIT` | 金叉/死叉挂单 |
| `NEXT_OPEN_FILL` | 挂起订单在下一根开盘成交 |
| `INSUFFICIENT_CASH` | 开盘现金不足一股，撤单 |
| `STOP_GAP` / `TAKE_PROFIT_GAP` | 开盘跳空触发止损/止盈 |
| `STOP_HIT` / `STOP_FIRST` / `TAKE_PROFIT_HIT` | 盘中触及止损/同根止损优先/盘中触及止盈 |
| `BASE_POSITION` | 做 T 建底仓 |
| `T_BUY_SUBMIT` / `T_BUY_FILL` / `T_BUY_EXPIRE` | 做 T 回落挂买、买单成交、三根未成交撤单 |
| `T_SELL_SUBMIT` / `T_SELL_FILL` | 做 T 止盈挂卖、卖单成交 |
| `EOD_CANCEL` / `EOD_FLATTEN` | 尾盘撤单 / 尾盘恢复底仓 |

### 附录 C · 错误码中文说明（前端）

| code | 文案 | 建议操作 |
| --- | --- | --- |
| `DATA_INSUFFICIENT` | 所选区间行情不完整：{详情} | 缩短区间或更换日期 |
| `DATA_SOURCE_UNAVAILABLE` | 富途行情服务暂不可用 | 稍后重试，或改用 CSV |
| `FUTU_PERMISSION_DENIED` | 富途账号没有该标的/周期的行情权限 | 联系管理员 |
| `FUTU_QUOTA_EXCEEDED` | 富途历史 K 线额度已用完 | 使用已缓存的标的，或等待额度恢复 |
| `INSUFFICIENT_CAPITAL` | 初始资金不足以买入设定的底仓 | 提高资金或降低底仓 |
| `JOB_TIMEOUT` | 回测超时（> {n} 秒） | 缩短区间 |
| `INTERRUPTED` | 服务重启导致任务中断 | 点击重试 |
| `ENGINE_ERROR` / `INTERNAL` | 回测引擎出错（任务号 {id}） | 联系管理员并提供任务号 |

### 附录 D · 参考资料

- 原型：[docs/prototype/backtest-workbench.html](./docs/prototype/backtest-workbench.html)（规则源码：`execution`、`makeBenchmark`、`riskExit`、`simulateRules`、`simulateIntraday`、`summarize`）
- [YPASS 接入指南](../YPAGE/docs/oidc-integration-guide.md)、[YPASS 内置 OIDC 规范](../YPAGE/docs/builtin-oidc-spec.md)
- [WorkBench OpenD 说明](../workbench/futu-opend/README.md)
- [NautilusTrader 回测文档](https://nautilustrader.io/docs/latest/concepts/backtesting/)
- [富途 OpenAPI 文档](https://openapi.futunn.com/futu-api-doc/)
- [Lightweight Charts 文档](https://tradingview.github.io/lightweight-charts/)
