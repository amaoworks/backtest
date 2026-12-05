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
  fast: 10,
  slow: 30,
  allocationPct: 100,
  stopLossPct: 0,
  takeProfitPct: 0,
  baseShares: 100,
  orderShares: 100,
  maxShares: 200,
  entryCents: 6,
  targetCents: 13,
  costCents: 0,
  fillRule: "through",
};

it("rejects a short average that is not shorter than the long average", () => {
  const result = validateSetup({
    ...setup,
    strategyId: "sma_cross",
    fast: 30,
    slow: 10,
  });
  expect(result).toEqual({
    ok: false,
    field: "fast",
    message: "短均线周期必须小于长均线周期。",
  });
});

it("locks an intraday strategy to five-minute bars", () => {
  expect(lockedPeriod("intraday_t", "1d")).toBe("5m");
  expect(
    validateSetup({ ...setup, strategyId: "intraday_t", period: "1d" }).ok,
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
  );
  expect(restored.label).toBe("QQQ 模板");
  expect(restored.symbol).toBe("US.QQQ");
  expect(restored.period).toBe("5m");
  expect(restored.adjustment).toBe("none");
  expect(restored.capital).toBe(50000);
  expect(restored.strategyId).toBe("sma_cross");
  expect(restored.fast).toBe(5);
  expect(restored.slow).toBe(20);
  expect(restored.allocationPct).toBe(50);
  expect(restored.stopLossPct).toBe(3);
  expect(restored.takeProfitPct).toBe(6);
  expect(mapBackendField("strategy.params.stop_loss_pct")).toBe("stopLossPct");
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
  expect(strategyDisplayName("sma_cross")).toBe("双均线交叉");
  expect(
    presetSummary("sma_cross", {
      fast: 8,
      slow: 21,
      allocation_pct: 80,
      stop_loss_pct: 5,
      take_profit_pct: 0,
    }),
  ).toBe("MA 8/21 · 仓位 80% · 止损 5%");
});
