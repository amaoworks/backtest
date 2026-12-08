# 内置策略、规则构建器与复合策略

## 策略与执行

| 策略 ID | 信号 |
| --- | --- |
| `buy_hold` | 区间首根开盘买入持有 |
| `sma_cross` | 短均线上穿长均线买入，下穿卖出 |
| `intraday_t` | 5 分钟行情下盘中做 T，尾盘恢复底仓 |
| `rsi_reversion` | Wilder RSI 收盘低于或等于超卖阈值时买入，高于或等于超买阈值时卖出 |
| `bollinger` | 收盘价低于布林下轨时买入，回到或超过中轨时卖出 |
| `breakout` | 收盘突破此前 N 根最高价时买入，跌破此前 N 根最低价时卖出 |
| `dca` | 从区间首根收盘起，每隔 N 根安排定投，单次预算受初始资金中的可用现金限制 |
| `rule_builder` | 按规则中的买入和卖出条件运行 |
| `composite` | 单标的多腿组合，各腿可做多或做空，支持净额撮合和分腿归因 |

除日内做 T 外，策略支持 `1d` 和 `5m`，周期参数以 K 线根数计。参考引擎与 NautilusTrader 共用策略和账本。收盘信号在下一根开盘按开盘价和可用现金执行，成交使用整股、费率和滑点。委托或持仓超过 NautilusTrader 的股数上限时，任务改用参考引擎完整重跑，结果会记录实际引擎并显示提示。定投预算包含手续费，无额外现金注入。移动窗口只读取当前及更早的数据，预热行情仅用于计算指标。止损和止盈按 OHLC 撮合，开盘跳空优先判断，盘中同时触发按止损优先。

## 新增内置策略

1. 在 `backend/src/backtest/strategies/` 新建模块。用 `Parameters` 和 Pydantic `Field` 声明参数默认值、标题、范围与步长。枚举使用 `Literal`，可用 `json_schema_extra={"choice_labels": {...}}` 给出选项文案。字段间比较声明成参数模型的 `parameter_rules`，后端校验和目录共用它。
2. 创建 `StrategyConfig[参数模型]` 子类，以 `Literal` 声明 ID。通过 `define_strategy` 提供名称、说明、支持周期、预热根数和模拟函数。收盘信号可用 `engine/rules.py` 的 `simulate_signals`、`Sizing` 和风险退出逻辑。
3. 把模块的 `DEFINITION` 加入 `registry.py`。注册表会生成策略 ID、请求联合类型和参数目录。常规数值及枚举参数由前端自动渲染。执行 `pnpm --dir frontend openapi:generate`，再用两个引擎覆盖参数校验和成交时点。

## 规则 JSON v1

提交回测或保存预设时，将规则文档放在 `strategy.params`，同时设置 `strategy.id` 为 `rule_builder`。完整 JSON Schema 由 Pydantic 生成，可在 `GET /api/strategies` 对应条目的 `params_schema` 获取。该条目的 `default_params` 是有效的双均线示例。现有预设表直接保存参数 JSON。

| 字段 | 内容 |
| --- | --- |
| `version` | 整数 `1` |
| `indicators` | 最多 16 个命名指标。名称唯一，最多 24 个英文字母、数字或下划线，首字符为字母或下划线 |
| `entry`、`exit` | 根节点均为 `{"kind":"group","op":"and","conditions":[...]}`，`op` 为 `and` 或 `or`，每组 1–16 个子节点，根组计第 1 层，最多 3 层。买卖合计最多 32 条叶子条件 |
| 叶子条件 | `kind` 为 `comparison`，`op` 为 `>`、`<`、`>=`、`<=`、`cross_up` 或 `cross_down`。左右操作数均可填有限数值（绝对值最大 10¹⁵），或填 `{"indicator":"指标名"}` |
| `sizing` | `{"type":"cash_pct","value":50}` 使用 50% 可用现金，范围 1–100%；`{"type":"shares","value":10}` 买入固定股数，范围 1–1,000,000 股。固定股数资金不足时取消该笔买单 |
| `risk` | `stop_loss_pct` 和 `trailing_stop_pct` 为 0–99%，`take_profit_pct` 为 0–500%，三者均以 0 关闭。可选 `max_holding_bars` 范围 1–50,000，留空或 `null` 关闭 |

| 指标 `type` | 每项的额外字段 |
| --- | --- |
| `close`、`open`、`volume` | 无 |
| `sma`、`ema`、`rsi`、`atr`、`highest`、`lowest` | `period` 为 1–500。最高价与最低价取此前 N 根，排除当前根 |
| `macd` | `fast`、`slow`、`signal` 为周期，均不超过 500 且 `fast < slow`。`component` 可选 `line`、`signal` 或 `hist` |
| `bollinger` | `period` 为 2–500，`deviations` 为 0.1–10 倍总体标准差。`component` 可选 `upper`、`middle` 或 `lower` |

上穿要求上一根左值小于或等于右值、当前根严格大于。下穿采用相反方向。条件组引用的任一值尚未预热或成交量缺失时，该组不发出信号。EMA 从初始窗口均值开始，RSI 和 ATR 使用 Wilder 平滑。追踪止损以持仓期间已经结束的 K 线最高价更新，最大持仓根数包含建仓当根，达到上限后的下一根开盘出场。独立运行的规则构建器采用单标的、只做多和整股撮合。

### 示例

以下规则在收盘上穿 20 根 EMA 且成交量为正时买入，收盘下穿 EMA 时卖出。

```json
{
  "version": 1,
  "indicators": [
    { "name": "close_px", "type": "close" },
    { "name": "ema20", "type": "ema", "period": 20 },
    { "name": "volume", "type": "volume" }
  ],
  "entry": {
    "kind": "group",
    "op": "and",
    "conditions": [
      {
        "kind": "comparison",
        "op": "cross_up",
        "left": { "indicator": "close_px" },
        "right": { "indicator": "ema20" }
      },
      {
        "kind": "comparison",
        "op": ">",
        "left": { "indicator": "volume" },
        "right": 0
      }
    ]
  },
  "exit": {
    "kind": "group",
    "op": "and",
    "conditions": [
      {
        "kind": "comparison",
        "op": "cross_down",
        "left": { "indicator": "close_px" },
        "right": { "indicator": "ema20" }
      }
    ]
  },
  "sizing": { "type": "cash_pct", "value": 50 },
  "risk": {
    "stop_loss_pct": 5,
    "take_profit_pct": 10,
    "trailing_stop_pct": 3,
    "max_holding_bars": 30
  }
}
```

## 复合策略 JSON v1

提交回测或保存预设时，将下方对象放在 `strategy`。`GET /api/strategies` 中的 `composite` 条目提供完整的 `params_schema` 和可用的 `default_params`。

| 参数 | 规则 |
| --- | --- |
| `version` | 整数 `1`，默认 `1` |
| `legs` | 1–6 条腿，至少启用一条。各腿 `id` 唯一，由英文字母、数字和下划线组成 |
| `benchmark_mode` | `base_leg` 取第一条启用的 `base` 腿，以其方向和配额在首根开盘建基准。无启用的底仓腿时回退至买入持有。`buy_hold` 直接使用买入持有 |
| `netting` | 默认 `true`，同根 K 线内部抵消反向意图后成交净单。设为 `false` 时按腿的列表顺序逐笔向主账本成交 |
| `initial_margin_pct` | 50–200，默认 100。新增净空头风险时，以拟成交价计算成交后空头市值，扣除本次手续费后的组合权益须覆盖其指定百分比。卖空所得对应等额空头负债。降低净风险可继续成交，区间内无强制平仓 |
| `borrow_fee_apr` | 0–50，默认 0。每个数据中出现的交易日，在最后一根 K 线完成所有成交后，对剩余净空头按 `空头股数 × 收盘价 × 年费率 / 100 / 365` 计提。最终交易日也计提，每个交易日仅计一次，休市日期无计提 |

每条腿含 `id`、`name`、`role`（`base` 或 `overlay`）、`direction`（`long` 或 `short`）、`allocation` 和带 `id` 的子策略。可用 `enabled: false` 停用某条腿。固定股数用 `{"type":"shares","value":100}`。百分比配额用 `{"type":"cash_pct","value":30}`，每次入场以初始资金的指定百分比为预算，按成交价、费用和空头保证金率折算整股。组合购买力以实际净持仓为准，固定股数遇到购买力不足时，整条意图撤销。

| 子策略 | 执行方式 |
| --- | --- |
| `hold` | 区间首根开盘按腿的方向和配额建仓并持有 |
| `t_trade` | 收盘生成触发单，之后可在 `1d` 或 `5m` K 线上成交。每条腿最多持有一笔 T 仓位 |
| `sma_cross`、`rsi_reversion`、`bollinger`、`breakout`、`rule_builder` | 复用对应独立策略的入场和出场信号，收盘判断、下一根开盘执行。腿的 `allocation` 决定下单量，子策略内的仓位参数不参与计算。空头腿在原入场信号卖空、出场信号买回，止损、止盈和追踪止损按空头方向计算 |

`gate` 默认为 `always`。可用 `above_prev_close`、`below_prev_close`、`above_session_open`、`below_session_open`、`above_sma` 或 `below_sma`。门控采用严格大于或小于，仅限制入场。信号腿在生成信号和下一根开盘时各判断一次，T 腿在挂单和触发成交前各判断一次。`prev_close` 指上一个有行情的交易日收盘。SMA 使用当前根之前已完成的 K 线，`sma_period` 默认为 20。缺少门控所需数据时，该根不开仓。

### 做 T 参数

- `trigger_mode: "breakout_up"` 从挂单时的收盘价上调 `entry_bps` 形成上涨触发价。做多是上涨突破买入，覆盖部分组合空头。做空是上涨后卖出，增加组合空头，后续回落平空。`pullback` 从挂单时的收盘价下调 `entry_bps`，用于回落买入或下破卖空。
- `entry_bps`、`target_bps`、`stop_bps` 都按比例计算，100 bps 等于 1%。止盈和止损以实际分配给该腿的入场成交价为基准，`stop_bps: 0` 关闭止损。入场和止盈采用 `touch` 时触价即可，采用 `through` 时需越过阈值至少 1 美分。突破买入、下破卖空和止损计入滑点，限价入场和限价止盈按触发价或有利跳空开盘价成交。
- `expire_bars` 从挂单后的下一根开始计数，到期根也可触发成交。每条腿同根最多成交一次，入场后的价格止盈、止损从下一根开始判断。`eod_flatten` 默认关闭，在 `5m` 开启后，尾盘撤销未成交的入场挂单，并平掉本腿剩余仓位。`cost_cents` 是每股往返的额外费用，外部成交的每边各计一半。

### 示例

以下配置在 VOO 上以 100% 初始保证金做空 100 股。价格向上突破时，买入的 30 股把组合空头减到 70 股，T 腿卖出后恢复空头底仓。在每股 500 美元的行情示例中，可设初始资金为 80,000 美元来运行 `1d` 和 `5m` 回测。

```json
{
  "id": "composite",
  "params": {
    "version": 1,
    "benchmark_mode": "base_leg",
    "netting": true,
    "initial_margin_pct": 100,
    "borrow_fee_apr": 0,
    "legs": [
      {
        "id": "base_short",
        "name": "做空底仓",
        "role": "base",
        "direction": "short",
        "allocation": { "type": "shares", "value": 100 },
        "strategy": { "id": "hold" }
      },
      {
        "id": "upside_t",
        "name": "上涨端做多 T",
        "role": "overlay",
        "direction": "long",
        "allocation": { "type": "shares", "value": 30 },
        "strategy": {
          "id": "t_trade",
          "params": {
            "trigger_mode": "breakout_up",
            "entry_bps": 20,
            "target_bps": 35,
            "stop_bps": 25,
            "expire_bars": 3,
            "fill_rule": "through",
            "eod_flatten": false,
            "cost_cents": 0
          }
        }
      }
    ]
  }
}
```

把第二条腿换成以下配置可测试逢高加空反 T。开仓后组合净空头为 130 股，买回该腿后恢复 100 股。初始资金和在途权益须覆盖加空后的保证金。

```json
{
  "id": "short_t",
  "name": "逢高加空反 T",
  "role": "overlay",
  "direction": "short",
  "allocation": { "type": "shares", "value": 30 },
  "strategy": {
    "id": "t_trade",
    "params": {
      "trigger_mode": "breakout_up",
      "entry_bps": 20,
      "target_bps": 35,
      "stop_bps": 25,
      "expire_bars": 3,
      "fill_rule": "through"
    }
  }
}
```

### 净额、费用与结果

主账本用有符号股数记录净仓位，部分平仓按股数比例分摊含开仓费用的平均成本。反手时先核算原方向的平仓盈亏和费用，再把余量及其费用记入新方向。空头基准在首根开盘卖空，计入滑点和开仓手续费。A 组盈亏为开仓净卖出收入减按收盘价回补的市值，融券费计入 B 组。

净额撮合按腿的列表顺序配对同根 K 线上的买卖意图，对冲部分以配对双方拟成交价的中点进行分腿划转，无外部费用。剩余同向份额按股数加权后向主账本下一单，组合手续费和额外成本只发生在剩余份额上，并按各腿的实际外部份额归集。组合购买力不足时优先撤销同方向靠后的建仓意图，再计算剩余订单的净额。融券费按空头腿股数比例分摊，当净头寸为零或为多头时无融券费。

组合实际成交在 `days[].events`，分腿委托、成交及撤销在 `days[].legEvents`，腿事件带 `legId` 和 `legName`。组合图表、总成交和平仓统计、成交 CSV 使用组合成交。 `summary.legs` 给出启用腿的费用、盈亏、开仓股数和成交统计。各腿净盈亏相加等于组合净盈亏，各腿费用相加等于组合总费用。分腿的已实现和未实现盈亏取决于各自建仓记录，组合的已实现和未实现盈亏取决于实际净仓位。融券费计入总费用和已实现盈亏，成交和平仓计数只统计成交事件。

启用空头腿的回测使用 NautilusTrader 的 `MARGIN` 账户。每根 K 线用原生总余额加持仓盯市盈亏核对权益，用总余额减带方向的原生开仓名义金额核对现金，并独立核对净股数。原生现金和权益通过扣减共用账本累计的融券费用与参考引擎对齐。只做多的策略使用 `CASH`。
