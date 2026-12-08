import type { components } from "../api/schema";
import type { Period, StrategyParams, StrategySchema } from "./form";
import type { ParameterIssue, ParameterSchema } from "./parameterSchema";
import { validateRuleLinks, type Rule } from "./ruleBuilder";

export type CompositeParams = components["schemas"]["CompositeParameters"];
export type CompositeLeg = components["schemas"]["CompositeLeg"];
export type LegStrategy = components["schemas"]["LegStrategy"];
export type TTradeParams = components["schemas"]["TTradeParameters"];

export const legStrategyNames: Record<LegStrategy["id"], string> = {
  hold: "持有",
  t_trade: "做 T",
  sma_cross: "双均线交叉",
  rsi_reversion: "RSI 超卖超买",
  bollinger: "布林带回归",
  breakout: "唐奇安通道突破",
  rule_builder: "规则构建器",
};

const defaultTTrade: TTradeParams = {
  trigger_mode: "breakout_up",
  entry_bps: 20,
  target_bps: 35,
  stop_bps: 25,
  expire_bars: 3,
  fill_rule: "through",
  eod_flatten: false,
  cost_cents: 0,
};

export function defaultLegStrategy(
  id: LegStrategy["id"],
  catalog: readonly StrategySchema[],
): LegStrategy {
  if (id === "hold") return { id, params: {} };
  if (id === "t_trade") return { id, params: { ...defaultTTrade } };
  const definition = catalog.find((item) => item.id === id);
  const params =
    definition?.default_params ??
    Object.fromEntries(
      definition?.params.map((field) => [field.key, field.default]) ?? [],
    );
  return { id, params: structuredClone(params) } as LegStrategy;
}

export function newCompositeLeg(legs: readonly CompositeLeg[]): CompositeLeg {
  const ids = new Set(legs.map(({ id }) => id));
  let number = 1;
  while (ids.has(`leg_${number}`)) number += 1;
  return {
    id: `leg_${number}`,
    name: `增强腿 ${number}`,
    enabled: true,
    role: "overlay",
    direction: "long",
    allocation: { type: "shares", value: 30 },
    gate: null,
    sma_period: null,
    strategy: { id: "hold", params: {} },
  };
}

export const compositeTemplateLabels = [
  "做空底仓 + 上涨顺势做 T（减空）",
  "做空底仓 + 逢高加空反 T",
  "多头底仓 + 回落做多 T",
  "做空底仓 + 均线对冲腿",
] as const;

export function compositeTemplate(
  template: (typeof compositeTemplateLabels)[number],
  defaults: CompositeParams,
  catalog: readonly StrategySchema[],
): CompositeParams {
  const result = structuredClone(defaults);
  const [base, overlay] = result.legs;
  switch (template) {
    case "做空底仓 + 逢高加空反 T":
      Object.assign(overlay, {
        id: "short_t",
        name: "逢高加空反 T",
        direction: "short",
      });
      break;
    case "多头底仓 + 回落做多 T":
      Object.assign(base, {
        id: "base_long",
        name: "多头底仓",
        direction: "long",
      });
      Object.assign(overlay, {
        id: "pullback_t",
        name: "回落做多 T",
        strategy: {
          id: "t_trade",
          params: { ...defaultTTrade, trigger_mode: "pullback" },
        },
      });
      break;
    case "做空底仓 + 均线对冲腿":
      Object.assign(overlay, {
        id: "sma_hedge",
        name: "均线对冲腿",
        allocation: { type: "cash_pct", value: 30 },
        strategy: defaultLegStrategy("sma_cross", catalog),
      });
      break;
  }
  return result;
}

export function validateComposite(
  params: StrategyParams,
  schema: ParameterSchema,
  period?: Period,
): ParameterIssue | null {
  const value = params as CompositeParams;
  if (!value.legs.some((leg) => leg.enabled !== false)) {
    return { field: "legs", message: "至少启用一条策略腿。" };
  }
  const ids = new Set<string>();
  for (const [index, leg] of value.legs.entries()) {
    const field = `legs.${index}`;
    if (ids.has(leg.id))
      return { field: `${field}.id`, message: "腿 ID 不能重复。" };
    ids.add(leg.id);
    const strategy = leg.strategy;
    const strategyField = `${field}.strategy.params`;
    if (
      period === "1d" &&
      leg.enabled !== false &&
      strategy.id === "t_trade" &&
      strategy.params?.eod_flatten
    ) {
      return {
        field: `${strategyField}.eod_flatten`,
        message: "日线做 T 无法开启尾盘平仓。请选择 5 分钟线或关闭尾盘平仓。",
      };
    }
    if (strategy.id === "sma_cross" && strategy.params) {
      const { fast = 10, slow = 30 } = strategy.params;
      if (fast >= slow)
        return {
          field: `${strategyField}.fast`,
          message: "短均线周期必须小于长均线周期。",
        };
    }
    if (strategy.id === "rsi_reversion" && strategy.params) {
      const { oversold = 30, overbought = 70 } = strategy.params;
      if (oversold >= overbought)
        return {
          field: `${strategyField}.oversold`,
          message: "超卖阈值必须小于超买阈值。",
        };
    }
    if (strategy.id === "rule_builder") {
      const ruleSchema = {
        ...schema.$defs?.RuleParameters,
        $defs: schema.$defs,
      };
      const issue = validateRuleLinks(strategy.params as Rule, ruleSchema);
      if (issue) return { ...issue, field: `${strategyField}.${issue.field}` };
    }
  }
  return null;
}

export function compositeSummary(params: StrategyParams): string | null {
  const value = params as CompositeParams;
  if (!Array.isArray(value.legs)) return null;
  const active = value.legs.filter((leg) => leg.enabled !== false);
  const details = active.map(
    ({ name, id, direction, allocation }) =>
      `${name.trim() || id}(${direction === "short" ? "空" : "多"}${allocation.value}${allocation.type === "shares" ? "股" : "%"})`,
  );
  const count =
    active.length === value.legs.length
      ? `${active.length} 条腿`
      : `${active.length}/${value.legs.length} 条腿启用`;
  return [
    count,
    details.join(" + "),
    value.netting === false ? "逐腿成交" : "净额",
  ]
    .filter(Boolean)
    .join(" · ");
}
