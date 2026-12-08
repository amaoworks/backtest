import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MetricsBar } from "../../src/features/workbench/MetricsBar";
import {
  filterTradeFills,
  TradesTable,
} from "../../src/features/workbench/TradesTable";
import type { ChartFill, Summary } from "../../src/features/workbench/types";
import {
  compositeTemplate,
  compositeTemplateLabels,
  defaultLegStrategy,
  newCompositeLeg,
  type CompositeParams,
} from "../../src/lib/composite";
import {
  presetSummary,
  validateSetup,
  validateStrategyParams,
  type SetupInput,
  type StrategySchema,
} from "../../src/lib/form";

const defaults: CompositeParams = {
  version: 1,
  benchmark_mode: "base_leg",
  netting: true,
  initial_margin_pct: 100,
  borrow_fee_apr: 0,
  legs: [
    {
      ...newCompositeLeg([]),
      id: "base_short",
      name: "做空底仓",
      role: "base",
      direction: "short",
      allocation: { type: "shares", value: 100 },
    },
    {
      ...newCompositeLeg([]),
      id: "upside_t",
      name: "上涨端做多 T",
      strategy: defaultLegStrategy("t_trade", []),
    },
  ],
};

const sma: StrategySchema = {
  id: "sma_cross",
  name: "双均线",
  description: "",
  periods: ["1d", "5m"],
  rules: [],
  params: [
    { key: "fast", label: "短均线", type: "integer", default: 10 },
    { key: "slow", label: "长均线", type: "integer", default: 30 },
  ],
};

const composite: StrategySchema = {
  id: "composite",
  editor: "composite",
  name: "复合策略",
  description: "",
  periods: ["1d", "5m"],
  params: [],
  rules: [],
  default_params: defaults,
  params_schema: {
    type: "object",
    required: ["legs"],
    properties: {
      netting: { type: "boolean" },
      initial_margin_pct: { type: "number", minimum: 50, maximum: 200 },
      legs: {
        type: "array",
        minItems: 1,
        maxItems: 6,
        items: {
          type: "object",
          properties: {
            enabled: { type: "boolean" },
            id: { type: "string", pattern: "^[A-Za-z0-9_]+$" },
            name: { type: "string", minLength: 1, maxLength: 64 },
          },
        },
      },
    },
  },
};

const setup: SetupInput = {
  source: "futu",
  symbol: "US.VOO",
  period: "1d",
  adjustment: "qfq",
  uploadId: "",
  start: "2024-01-02",
  end: "2024-01-05",
  capital: 80000,
  feeBps: 1,
  slippageBps: 2,
  strategyId: "composite",
  paramsByStrategy: {},
};

describe("composite parameters", () => {
  it("shares the backend default and provides independent template configurations", () => {
    const templates = compositeTemplateLabels.map((label) =>
      compositeTemplate(label, defaults, [sma]),
    );
    expect(templates[0]).toEqual(defaults);
    expect(templates[1].legs[1]).toMatchObject({
      direction: "short",
      strategy: { id: "t_trade" },
    });
    expect(templates[2].legs[0].direction).toBe("long");
    expect(templates[2].legs[1].strategy).toMatchObject({
      params: { trigger_mode: "pullback" },
    });
    expect(templates[3].legs[1]).toMatchObject({
      allocation: { type: "cash_pct", value: 30 },
      strategy: { id: "sma_cross", params: { fast: 10, slow: 30 } },
    });
    templates[0].legs[0].name = "已修改";
    expect(defaults.legs[0].name).toBe("做空底仓");
    const leg = newCompositeLeg(defaults.legs);
    expect(newCompositeLeg([...defaults.legs, leg]).id).not.toBe(leg.id);
  });

  it("checks schema fields, unique IDs, enabled legs, and daily EOD validation", () => {
    expect(validateSetup(setup, composite)).toEqual({ ok: true });
    const params = structuredClone(defaults);
    params.initial_margin_pct = 201;
    expect(validateStrategyParams(composite, params)?.field).toBe(
      "initial_margin_pct",
    );
    params.initial_margin_pct = 100;
    params.legs[1].name = " ";
    expect(validateStrategyParams(composite, params)?.field).toBe(
      "legs.1.name",
    );
    params.legs[1].name = defaults.legs[1].name;
    params.legs[1].id = "base_short";
    expect(validateStrategyParams(composite, params)).toMatchObject({
      field: "legs.1.id",
      message: "腿 ID 不能重复。",
    });
    params.legs[1].id = "upside_t";
    params.legs.forEach((leg) => {
      leg.enabled = false;
    });
    expect(validateStrategyParams(composite, params)?.field).toBe("legs");
    params.legs.forEach((leg) => {
      leg.enabled = true;
    });
    const tTrade = params.legs[1].strategy;
    if (tTrade.id !== "t_trade" || !tTrade.params)
      throw new Error("Expected a T leg with default parameters");
    tTrade.params.eod_flatten = true;
    const configured = { ...setup, paramsByStrategy: { composite: params } };
    expect(validateSetup(configured, composite)).toMatchObject({
      field: "legs.1.strategy.params.eod_flatten",
      message: expect.stringContaining("日线"),
    });
    expect(validateSetup({ ...configured, period: "5m" }, composite)).toEqual({
      ok: true,
    });
    params.legs[1].enabled = false;
    expect(validateSetup(configured, composite)).toEqual({ ok: true });
  });

  it("summarizes enabled legs, signed allocations and execution mode", () => {
    expect(presetSummary(composite, defaults)).toBe(
      "2 条腿 · 做空底仓(空100股) + 上涨端做多 T(多30股) · 净额",
    );
    const params = compositeTemplate(compositeTemplateLabels[3], defaults, [
      sma,
    ]);
    params.netting = false;
    expect(presetSummary(composite, params)).toContain(
      "均线对冲腿(多30%) · 逐腿成交",
    );
    params.legs[1].enabled = false;
    expect(presetSummary(composite, params)).toBe(
      "1/2 条腿启用 · 做空底仓(空100股) · 逐腿成交",
    );
  });
});

it("renders short exposure, floating loss and sleeve attribution in MetricsBar", () => {
  const summary: Summary = {
    netPnl: -20,
    netReturn: -0.002,
    benchmarkPnl: -10,
    delta: -10,
    ddA: 10,
    ddB: 20,
    pctA: 0.1,
    pctB: 0.2,
    closed: 1,
    wins: 1,
    winRate: 1,
    maxPosition: 100,
    totalFees: 2,
    openPosition: { quantity: -70, unrealizedPnl: -25 },
    legs: [
      {
        id: "base_short",
        name: "VOO 空头底仓",
        role: "base",
        direction: "short",
        netPnl: -15,
        realizedPnl: 0,
        unrealizedPnl: -15,
        totalFees: 1,
        fills: 1,
        closed: 0,
        wins: 0,
        openPosition: { quantity: -100, unrealizedPnl: -15 },
      },
    ],
  };
  const render = () =>
    renderToStaticMarkup(
      createElement(MetricsBar, { summaryDoc: { summary } }),
    );
  const html = render();
  expect(html).toContain("空头 70 股");
  expect(html).toContain("浮亏 -$25.00");
  expect(html).toContain("<caption>分腿收益归因</caption>");
  expect(html).toContain("VOO 空头底仓");
  expect(html).toContain("空头 100 股");

  summary.openPosition = { quantity: 5, unrealizedPnl: 8 };
  expect(render()).toContain("多头 5 股");
  expect(render()).toContain("浮盈 +$8.00");
  summary.openPosition = { quantity: 0, unrealizedPnl: 0 };
  delete summary.legs;
  expect(render()).toContain("空仓");
  expect(render()).not.toContain("分腿收益归因");
});

it("lists sleeve fills and filters by stable leg ID and side", () => {
  const physical: ChartFill = {
    date: "2024-01-02",
    ts: "2024-01-02T16:00:00-05:00",
    kind: "fill",
    side: "SELL",
    barIndex: 0,
    orderId: 1,
    price: 100,
    quantity: 70,
    reasonCode: "COMPOSITE_NET_FILL",
    reason: "组合净额",
  };
  const sleeves: ChartFill[] = [
    { ...physical, orderId: 2, legId: "base", legName: "卖出底仓" },
    { ...physical, orderId: 3, legId: "hedge", side: "BUY" },
    { ...physical, orderId: 4, legId: "hedge" },
  ];
  expect(
    filterTradeFills(sleeves, "ALL", "base").map(({ orderId }) => orderId),
  ).toEqual([2]);
  expect(
    filterTradeFills(sleeves, "BUY", "hedge").map(({ orderId }) => orderId),
  ).toEqual([3]);
  expect(filterTradeFills([physical], "ALL", "hedge")).toEqual([]);
  const render = (scope: "portfolio" | "legs") =>
    renderToStaticMarkup(
      createElement(TradesTable, {
        fills: [physical],
        legFills: sleeves,
        scope,
        onScopeChange: () => {},
        selectedOrder: null,
        onSelectTrade: () => {},
      }),
    );
  expect(render("portfolio")).toContain("组合净额");
  expect(render("portfolio")).not.toContain("卖出底仓");
  expect(render("legs")).toContain("按策略腿筛选成交");
  expect(render("legs")).toContain("卖出底仓");
  expect(render("legs")).toContain("<td>hedge</td>");
});
