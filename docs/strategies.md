# 内置策略与规则构建器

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

上穿要求上一根左值小于或等于右值、当前根严格大于。下穿采用相反方向。条件组引用的任一值尚未预热或成交量缺失时，该组不发出信号。EMA 从初始窗口均值开始，RSI 和 ATR 使用 Wilder 平滑。追踪止损以持仓期间已经结束的 K 线最高价更新，最大持仓根数包含建仓当根，达到上限后的下一根开盘出场。V1 采用单标的、只做多和整股撮合。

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
