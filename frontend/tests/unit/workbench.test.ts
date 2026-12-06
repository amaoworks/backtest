import { expect, it } from "vitest";
import { overlayCompatibility } from "../../src/lib/compare";
import { describeJobError } from "../../src/lib/errors";
import {
  calendarSpanDays,
  dateRangePreset,
  lockedPeriod,
  mapBackendField,
  normalizeUsSymbol,
  parseSymbolBatch,
  presetSummary,
  setupFromJobConfig,
  strategyDisplayName,
  validateSetup,
  strategyParams,
  suggestPresetName,
  type StrategySchema,
  type SetupInput,
} from "../../src/lib/form";
import { playbackFrame } from "../../src/lib/playback";
import {
  drawdownPercent,
  reviewStamp,
  shares,
  signedMoney,
} from "../../src/lib/time";

const setup: SetupInput = {
  source: "futu",
  symbol: "US.SPY",
  period: "1d",
  adjustment: "qfq",
  uploadId: "",
  start: "2024-01-02",
  end: "2024-01-05",
  capital: 25000,
  feeBps: 1,
  slippageBps: 2,
  strategyId: "buy_hold",
  paramsByStrategy: {},
};

const sma: StrategySchema = {
  id: "sma_cross",
  name: "双均线交叉",
  description: "收盘交叉时发出信号",
  periods: ["1d", "5m"],
  params: [
    {
      key: "fast",
      label: "短均线",
      type: "integer",
      default: 10,
      min: 1,
      max: 499,
      step: 1,
    },
    {
      key: "slow",
      label: "长均线",
      type: "integer",
      default: 30,
      min: 2,
      max: 500,
      step: 1,
    },
    {
      key: "allocation_pct",
      label: "仓位",
      type: "number",
      default: 100,
      min: 1,
      max: 100,
      step: 0.1,
    },
    {
      key: "stop_loss_pct",
      label: "止损",
      type: "number",
      default: 0,
      min: 0,
      max: 99,
      step: 0.1,
    },
  ],
  rules: [{ expr: "fast < slow", message: "短均线周期必须小于长均线周期。" }],
  summary: [
    { text: "MA {fast}/{slow}" },
    { text: "仓位 {allocation_pct}%", omit_default: "allocation_pct" },
    { text: "止损 {stop_loss_pct}%", omit_default: "stop_loss_pct" },
  ],
  preset_name: "双均线 {fast}/{slow}",
};

it("validates defaults, steps, and cross-field rules from the strategy catalog", () => {
  const input = { ...setup, strategyId: sma.id };
  expect(strategyParams(input, sma)).toEqual({
    fast: 10,
    slow: 30,
    allocation_pct: 100,
    stop_loss_pct: 0,
  });
  expect(validateSetup(input, sma).ok).toBe(true);
  expect(
    validateSetup(
      {
        ...input,
        paramsByStrategy: { sma_cross: { fast: 30, slow: 10 } },
      },
      sma,
    ),
  ).toEqual({
    ok: false,
    field: "fast",
    message: "短均线周期必须小于长均线周期。",
  });
  expect(
    validateSetup(
      {
        ...input,
        paramsByStrategy: { sma_cross: { allocation_pct: 80.05 } },
      },
      sma,
    ),
  ).toMatchObject({ ok: false, field: "allocation_pct" });
});

it("locks a strategy to its one supported period", () => {
  const intraday: StrategySchema = {
    id: "intraday_t",
    name: "日内做 T",
    description: "",
    periods: ["5m"],
    params: [],
    rules: [],
  };
  expect(lockedPeriod(intraday, "1d")).toBe("5m");
  expect(
    validateSetup({ ...setup, strategyId: intraday.id }, intraday).ok,
  ).toBe(true);
});

it("hides bars, position points, and events after the playback cursor", () => {
  const bars = [
    { time: "09:35", position: 100 },
    { time: "09:40", position: 200 },
    { time: "09:45", position: 100 },
  ];
  const events = [
    { barIndex: 0, kind: "fill" },
    { barIndex: 1, kind: "fill" },
    { barIndex: 2, kind: "cancel" },
  ];
  const frame = playbackFrame(bars, events, 1);
  expect(frame.bars.map((bar) => bar.time)).toEqual(["09:35", "09:40"]);
  expect(frame.position).toEqual([
    { time: "09:35", value: 100 },
    { time: "09:40", value: 200 },
  ]);
  expect(frame.events.map((event) => event.barIndex)).toEqual([0, 1]);
});

it("stamps each daily bar with its own session date", () => {
  const stamps = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"].map(
    (date) => reviewStamp("2024-01-03", { time: "16:00", date }),
  );
  expect(new Set(stamps).size).toBe(stamps.length);
  expect(stamps[1]).toBe("2024-01-03T16:00");
});

it("disables the benchmark overlay when the benchmark key differs", () => {
  const current = {
    compareKey: "hash|2024-01-02|2024-01-05|25000",
    benchmarkKey: "hold|1|2",
    dates: ["2024-01-02", "2024-01-03"],
  };
  const decision = overlayCompatibility(current, {
    ...current,
    benchmarkKey: "hold|1|5",
  });
  expect(decision.overlay).toBe(true);
  expect(decision.deltaOverlay).toBe(false);
  expect(decision.reason).toBe(
    "两次回测的基准不同，可切换到累计盈亏或回撤查看叠加",
  );
});

it("maps error codes to Chinese guidance per SPEC appendix C", () => {
  const timeout = describeJobError("JOB_TIMEOUT", null, "job-1");
  expect(timeout.action).toBe("缩短区间");
  expect(timeout.canRetry).toBe(true);

  const perm = describeJobError("FUTU_PERMISSION_DENIED", null);
  expect(perm.action).toBe("联系管理员");
  expect(perm.canRetry).toBe(false);
});

it("restores setup form fields from historical job config as template", () => {
  const restored = setupFromJobConfig(
    setup,
    {
      data: {
        source: "futu",
        symbol: "US.QQQ",
        period: "5m",
        adjustment: "none",
      },
      start: "2024-02-01",
      end: "2024-02-10",
      capital: 50000,
      fee_bps: 1.5,
      slippage_bps: 2.5,
      strategy: {
        id: "sma_cross",
        params: {
          fast: 5,
          slow: 20,
          allocation_pct: 50,
          stop_loss_pct: 3,
          take_profit_pct: 6,
        },
      },
    },
    "QQQ 模板",
    [sma],
  );
  expect(restored.label).toBe("QQQ 模板");
  expect(restored.symbol).toBe("US.QQQ");
  expect(restored.period).toBe("5m");
  expect(restored.adjustment).toBe("none");
  expect(restored.capital).toBe(50000);
  expect(restored.strategyId).toBe("sma_cross");
  expect(strategyParams(restored, sma)).toEqual({
    fast: 5,
    slow: 20,
    allocation_pct: 50,
    stop_loss_pct: 3,
    take_profit_pct: 6,
  });
  expect(mapBackendField("strategy.sma_cross.params.stop_loss_pct")).toBe(
    "stop_loss_pct",
  );
});

it("formats signed currency, drawdown percent, and integer shares", () => {
  expect(signedMoney(1234.5)).toBe("+$1,234.50");
  expect(signedMoney(-12.3)).toBe("-$12.30");
  expect(signedMoney(0.001)).toBe("$0.00");
  expect(drawdownPercent(4.567)).toBe("4.57%");
  expect(shares(12000)).toBe("12,000");
});

it("normalizes symbols, parses batch imports, and builds date/strategy helpers", () => {
  expect(normalizeUsSymbol("nvda")).toBe("US.NVDA");
  expect(normalizeUsSymbol("us.spy")).toBe("US.SPY");
  expect(parseSymbolBatch("SPY, qqq\nNVDA；AAPL")).toEqual([
    "SPY",
    "qqq",
    "NVDA",
    "AAPL",
  ]);
  expect(calendarSpanDays("2024-01-01", "2024-01-10")).toBe(10);
  const ytd = dateRangePreset("ytd", new Date("2025-06-15T12:00:00Z"));
  expect(ytd).toEqual({ start: "2025-01-01", end: "2025-06-14" });
  expect(strategyDisplayName([sma], "sma_cross")).toBe("双均线交叉");
  expect(
    presetSummary(sma, {
      fast: 8,
      slow: 21,
      allocation_pct: 80,
      stop_loss_pct: 5,
    }),
  ).toBe("MA 8/21 · 仓位 80% · 止损 5%");
  expect(suggestPresetName({ ...setup, strategyId: "sma_cross" }, sma)).toBe(
    "双均线 10/30",
  );
});
