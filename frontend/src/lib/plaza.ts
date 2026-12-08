import type {
  PlazaScope,
  PlazaSort,
  PlazaStrategyItem,
} from "../features/workbench/types";
import { legStrategyNames, type CompositeParams } from "./composite";
import type { StrategyParams, StrategySchema } from "./form";
import {
  conditionCount,
  indicatorLabels,
  type Group,
  type Rule,
} from "./ruleBuilder";

export interface PlazaFilters {
  q?: string;
  strategyId?: string;
  period?: string;
  scope?: PlazaScope;
  sort?: PlazaSort;
  limit?: number;
}

export function buildPlazaQuery(filters: PlazaFilters): string {
  const search = new URLSearchParams();
  const values = {
    q: filters.q?.trim(),
    strategy_id: filters.strategyId,
    period: filters.period,
    scope: filters.scope,
    sort: filters.sort,
    limit: filters.limit?.toString(),
  };
  for (const [key, value] of Object.entries(values)) {
    if (value) search.set(key, value);
  }
  const query = search.toString();
  return query ? `/api/strategy-plaza?${query}` : "/api/strategy-plaza";
}

export function plazaItemToJobConfig(
  item: PlazaStrategyItem,
): Record<string, unknown> {
  return {
    data: { period: item.period },
    capital: item.capital,
    fee_bps: item.fee_bps,
    slippage_bps: item.slippage_bps,
    strategy: { id: item.strategy_id, params: item.params },
  };
}

function formatRuleGroup(group: Group): string {
  const count = conditionCount(group);
  if (!count) return "未设置条件";
  return `${group.op === "and" ? "全部满足" : "任一满足"} · ${count} 条条件`;
}

function formatRuleLines(rule: Rule): string[] {
  const indicators = rule.indicators?.map((indicator) => {
    const label = indicatorLabels[indicator.type];
    if (indicator.type === "macd") {
      return `${indicator.name}（${label} ${indicator.fast}/${indicator.slow}/${indicator.signal}）`;
    }
    return `${indicator.name}（${label}${"period" in indicator ? ` ${indicator.period}` : ""}）`;
  });
  if (!rule.entry || !rule.exit || !rule.sizing || !rule.risk) return [];
  const { sizing, risk } = rule;
  const pct = (value: number) => (value > 0 ? `${value}%` : "关闭");
  return [
    `指标：${indicators?.join("、") || "无"}`,
    `买入：${formatRuleGroup(rule.entry)}`,
    `卖出：${formatRuleGroup(rule.exit)}`,
    `仓位：${sizing.type === "shares" ? `固定 ${sizing.value} 股` : `可用现金的 ${sizing.value}%`}`,
    `风控：止损 ${pct(risk.stop_loss_pct)} · 止盈 ${pct(risk.take_profit_pct)} · 追踪止损 ${pct(risk.trailing_stop_pct)} · 时间退出 ${risk.max_holding_bars ? `${risk.max_holding_bars} 根 K 线` : "关闭"}`,
  ];
}

function formatCompositeLines(
  value: CompositeParams,
  catalog: readonly StrategySchema[],
): string[] {
  if (!Array.isArray(value.legs)) return [];
  return [
    `执行：${value.netting ? "净额撮合" : "逐腿成交"} · 基准 ${value.benchmark_mode === "base_leg" ? "底仓腿" : "买入持有"}`,
    "仓位调整：按各腿入场和退出信号及配额执行",
    `信号冲突：${value.netting ? "同根 K 线反向意图先抵消" : "按策略腿顺序执行"}`,
    `空头成本：初始保证金 ${value.initial_margin_pct}% · 年化融券费 ${value.borrow_fee_apr}%`,
    ...value.legs.map((leg) => {
      const strategy =
        catalog.find((item) => item.id === leg.strategy.id)?.name ??
        legStrategyNames[leg.strategy.id];
      return [
        leg.name || leg.id,
        leg.role === "base" ? "底仓" : "叠加",
        leg.direction === "short" ? "做空" : "做多",
        leg.allocation.type === "shares"
          ? `${leg.allocation.value} 股`
          : `初始资金的 ${leg.allocation.value}%`,
        strategy,
        ...(leg.enabled === false ? ["已停用"] : []),
      ].join(" · ");
    }),
  ];
}

export function formatPlazaParameterLines(
  definition: StrategySchema | undefined,
  params: StrategyParams,
  catalog: readonly StrategySchema[] = [],
): string[] {
  if (definition?.id === "rule_builder") return formatRuleLines(params as Rule);
  if (definition?.id === "composite")
    return formatCompositeLines(params as CompositeParams, catalog);
  return (
    definition?.params.map((field) => {
      const value = params[field.key] ?? field.default;
      const choiceLabel = field.choices?.find(
        (choice) => choice.value === value,
      )?.label;
      return `${field.label}：${choiceLabel ?? String(value)}`;
    }) ?? []
  );
}
