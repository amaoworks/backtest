import { describe, expect, it } from "vitest";
import type { PlazaStrategyItem } from "../../src/features/workbench/types";
import {
  defaultLegStrategy,
  newCompositeLeg,
  type CompositeParams,
} from "../../src/lib/composite";
import {
  setupFromJobConfig,
  validateStrategySetup,
  type SetupInput,
  type StrategySchema,
} from "../../src/lib/form";
import {
  buildPlazaQuery,
  formatPlazaParameterLines,
  plazaItemToJobConfig,
} from "../../src/lib/plaza";
import { comparison, group, type Rule } from "../../src/lib/ruleBuilder";

const sma: StrategySchema = {
  id: "sma_cross",
  name: "双均线交叉",
  description: "",
  periods: ["1d", "5m"],
  params: [
    {
      key: "fast",
      label: "短均线",
      type: "integer",
      default: 10,
      min: 1,
      max: 499,
    },
    {
      key: "slow",
      label: "长均线",
      type: "integer",
      default: 30,
      min: 2,
      max: 500,
    },
  ],
  rules: [{ expr: "fast < slow", message: "短均线周期必须小于长均线周期。" }],
};

const setup: SetupInput = {
  source: "upload",
  symbol: "US.SPY",
  period: "5m",
  adjustment: "qfq",
  uploadId: "",
  start: "",
  end: "",
  capital: 25000,
  feeBps: 1,
  slippageBps: 2,
  strategyId: sma.id,
  paramsByStrategy: {},
};

describe("Strategy Plaza", () => {
  it("builds a default URL and encodes search and filters", () => {
    expect(buildPlazaQuery({ q: "  ", strategyId: "", period: "" })).toBe(
      "/api/strategy-plaza",
    );
    const url = new URL(
      buildPlazaQuery({
        q: "  均线 & 作者  ",
        strategyId: "sma_cross",
        period: "1d",
        scope: "mine",
        sort: "popular",
        limit: 30,
      }),
      "http://localhost",
    );
    expect(url.pathname).toBe("/api/strategy-plaza");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      q: "均线 & 作者",
      strategy_id: "sma_cross",
      period: "1d",
      scope: "mine",
      sort: "popular",
      limit: "30",
    });
  });

  it("loads only the strategy, period and execution settings into the workbench", () => {
    const item: PlazaStrategyItem = {
      id: "shared-1",
      name: "均线示例",
      description: null,
      strategy_id: "sma_cross",
      params: { fast: 8, slow: 21 },
      period: "1d",
      capital: 35000,
      fee_bps: 1.5,
      slippage_bps: 0,
      author_name: "作者",
      is_mine: false,
      can_delete: false,
      imports_count: 1,
      source_preset_id: null,
      imported_preset_id: null,
      created_at: null,
      updated_at: null,
    };
    const config = plazaItemToJobConfig(item);
    expect(config).toEqual({
      data: { period: "1d" },
      capital: 35000,
      fee_bps: 1.5,
      slippage_bps: 0,
      strategy: { id: "sma_cross", params: { fast: 8, slow: 21 } },
    });
    const market = {
      ...setup,
      uploadId: "csv-1",
      start: "2024-01-02",
      end: "2024-01-05",
    };
    expect(setupFromJobConfig(market, config, item.name, [sma])).toEqual({
      ...market,
      label: item.name,
      period: "1d",
      capital: 35000,
      feeBps: 1.5,
      slippageBps: 0,
      paramsByStrategy: { sma_cross: { fast: 8, slow: 21 } },
    });
  });

  it("formats numeric defaults and enum choice labels", () => {
    const intraday: StrategySchema = {
      ...sma,
      id: "intraday_t",
      params: [
        sma.params[0],
        {
          key: "fill_rule",
          label: "限价成交模型",
          type: "enum",
          default: "touch",
          choices: [{ value: "through", label: "穿价成交" }],
        },
      ],
    };
    expect(
      formatPlazaParameterLines(intraday, { fill_rule: "through" }),
    ).toEqual(["短均线：10", "限价成交模型：穿价成交"]);
    expect(formatPlazaParameterLines(undefined, {})).toEqual([]);
  });

  it("summarizes rule indicators, nested conditions, sizing and risk", () => {
    const rule: Rule = {
      version: 1,
      indicators: [{ type: "rsi", name: "rsi14", period: 14 }],
      entry: group(
        comparison({ indicator: "rsi14" }, "cross_up", 30),
        group(comparison(1, "<", 2)),
      ),
      exit: {
        ...group(comparison({ indicator: "rsi14" }, ">=", 70)),
        op: "or",
      },
      sizing: { type: "cash_pct", value: 75 },
      risk: {
        stop_loss_pct: 5,
        take_profit_pct: 12,
        trailing_stop_pct: 0,
        max_holding_bars: 10,
      },
    };
    expect(
      formatPlazaParameterLines(
        { ...sma, id: "rule_builder", params: [] },
        rule,
      ),
    ).toEqual([
      "指标：rsi14（RSI 14）",
      "买入：全部满足 · 2 条条件",
      "卖出：任一满足 · 1 条条件",
      "仓位：可用现金的 75%",
      "风控：止损 5% · 止盈 12% · 追踪止损 关闭 · 时间退出 10 根 K 线",
    ]);
  });

  it("describes composite execution, conflicts and each leg using catalog names", () => {
    const base = {
      ...newCompositeLeg([]),
      name: "对冲底仓",
      role: "base",
      direction: "short",
    } as const;
    const overlay = {
      ...newCompositeLeg([base]),
      name: "均线增强",
      enabled: false,
      allocation: { type: "cash_pct", value: 20 },
      strategy: defaultLegStrategy("sma_cross", [sma]),
    } as const;
    const composite: CompositeParams = {
      version: 1,
      benchmark_mode: "base_leg",
      netting: true,
      initial_margin_pct: 120,
      borrow_fee_apr: 3,
      legs: [base, overlay],
    };
    const definition: StrategySchema = { ...sma, id: "composite", params: [] };
    expect(formatPlazaParameterLines(definition, composite, [sma])).toEqual([
      "执行：净额撮合 · 基准 底仓腿",
      "仓位调整：按各腿入场和退出信号及配额执行",
      "信号冲突：同根 K 线反向意图先抵消",
      "空头成本：初始保证金 120% · 年化融券费 3%",
      "对冲底仓 · 底仓 · 做空 · 30 股 · 持有",
      "均线增强 · 叠加 · 做多 · 初始资金的 20% · 双均线交叉 · 已停用",
    ]);
    expect(
      formatPlazaParameterLines(definition, {
        ...composite,
        netting: false,
      })[2],
    ).toBe("信号冲突：按策略腿顺序执行");
  });

  it("validates publishable parameters independently of market data", () => {
    expect(validateStrategySetup(setup, sma)).toBeNull();
    expect(validateStrategySetup({ ...setup, capital: 0 }, sma)).toMatchObject({
      field: "capital",
    });
    expect(
      validateStrategySetup({ ...setup, feeBps: 1.01 }, sma),
    ).toMatchObject({ field: "feeBps" });
    expect(
      validateStrategySetup(
        { ...setup, paramsByStrategy: { sma_cross: { fast: 21, slow: 8 } } },
        sma,
      ),
    ).toMatchObject({ field: "fast" });
  });
});
