import { z } from "zod";

export type StrategyId = "buy_hold" | "sma_cross" | "intraday_t";
export type Period = "1d" | "5m";

export interface SetupInput {
  label?: string;
  source: "futu" | "upload";
  symbol: string;
  period: Period;
  adjustment: "qfq" | "none";
  uploadId: string;
  start: string;
  end: string;
  capital: number;
  feeBps: number;
  slippageBps: number;
  strategyId: StrategyId;
  fast: number;
  slow: number;
  allocationPct: number;
  stopLossPct: number;
  takeProfitPct: number;
  baseShares: number;
  orderShares: number;
  maxShares: number;
  entryCents: number;
  targetCents: number;
  costCents: number;
  fillRule: "through" | "touch";
}

export interface FieldError {
  ok: false;
  field: string;
  message: string;
}

export function lockedPeriod(strategyId: StrategyId, period: Period): Period {
  return strategyId === "intraday_t" ? "5m" : period;
}

const setupSchema = z
  .object({
    label: z.string().max(48, "任务标签最多 48 个字。").optional(),
    source: z.enum(["futu", "upload"]),
    symbol: z.string(),
    period: z.enum(["1d", "5m"]),
    adjustment: z.enum(["qfq", "none"]),
    uploadId: z.string(),
    start: z.string().min(1, "开始日期必须早于或等于结束日期。"),
    end: z.string().min(1, "开始日期必须早于或等于结束日期。"),
    capital: z
      .number()
      .refine(
        (value) =>
          Number.isFinite(value) && value >= 1 && value <= 1_000_000_000,
        "初始资金必须在 1 和 1000000000 之间。",
      ),
    feeBps: z
      .number()
      .refine(
        (value) => Number.isFinite(value) && value >= 0 && value <= 100,
        "费率必须在 0 和 100 个基点之间。",
      ),
    slippageBps: z
      .number()
      .refine(
        (value) => Number.isFinite(value) && value >= 0 && value <= 100,
        "滑点必须在 0 和 100 个基点之间。",
      ),
    strategyId: z.enum(["buy_hold", "sma_cross", "intraday_t"]),
    fast: z.number(),
    slow: z.number(),
    allocationPct: z.number(),
    stopLossPct: z.number(),
    takeProfitPct: z.number(),
    baseShares: z.number(),
    orderShares: z.number(),
    maxShares: z.number(),
    entryCents: z.number(),
    targetCents: z.number(),
    costCents: z.number(),
    fillRule: z.enum(["through", "touch"]),
  })
  .superRefine((input, ctx) => {
    const period = lockedPeriod(input.strategyId, input.period);
    if (input.start > input.end) {
      ctx.addIssue({
        code: "custom",
        path: ["start"],
        message: "开始日期必须早于或等于结束日期。",
      });
    }
    if (
      input.source === "futu" &&
      !/^US\.[A-Z][A-Z0-9.]{0,15}$/.test(input.symbol)
    ) {
      ctx.addIssue({
        code: "custom",
        path: ["symbol"],
        message: "请输入富途美股代码，例如 US.SPY。",
      });
    }
    if (input.source === "upload" && !input.uploadId) {
      ctx.addIssue({
        code: "custom",
        path: ["uploadId"],
        message: "请选择上传的行情。",
      });
    }
    if (input.strategyId === "intraday_t" && period !== "5m") {
      ctx.addIssue({
        code: "custom",
        path: ["period"],
        message: "日内做 T 需要 5 分钟行情。",
      });
    }
    if (input.strategyId === "sma_cross") {
      if (!Number.isInteger(input.fast) || input.fast < 1 || input.fast > 499) {
        ctx.addIssue({
          code: "custom",
          path: ["fast"],
          message: "短均线周期必须在 1 到 499 之间。",
        });
      }
      if (!Number.isInteger(input.slow) || input.slow < 2 || input.slow > 500) {
        ctx.addIssue({
          code: "custom",
          path: ["slow"],
          message: "长均线周期必须在 2 到 500 之间。",
        });
      }
      if (!(input.fast < input.slow)) {
        ctx.addIssue({
          code: "custom",
          path: ["fast"],
          message: "短均线周期必须小于长均线周期。",
        });
      }
      if (
        !Number.isFinite(input.allocationPct) ||
        input.allocationPct < 1 ||
        input.allocationPct > 100
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["allocationPct"],
          message: "单次投入比例必须在 1% 到 100% 之间。",
        });
      }
      if (
        !Number.isFinite(input.stopLossPct) ||
        input.stopLossPct < 0 ||
        input.stopLossPct > 99
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["stopLossPct"],
          message: "止损比例必须在 0% 到 99% 之间。",
        });
      }
      if (
        !Number.isFinite(input.takeProfitPct) ||
        input.takeProfitPct < 0 ||
        input.takeProfitPct > 500
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["takeProfitPct"],
          message: "止盈比例必须在 0% 到 500% 之间。",
        });
      }
    }
    if (input.strategyId === "intraday_t") {
      if (
        !Number.isInteger(input.baseShares) ||
        input.baseShares < 0 ||
        input.baseShares > 10000
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["baseShares"],
          message: "底仓股数必须在 0 到 10000 之间。",
        });
      }
      if (
        !Number.isInteger(input.orderShares) ||
        input.orderShares < 1 ||
        input.orderShares > 10000
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["orderShares"],
          message: "每单股数必须在 1 到 10000 之间。",
        });
      }
      if (
        !Number.isInteger(input.maxShares) ||
        input.maxShares < 1 ||
        input.maxShares > 20000
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["maxShares"],
          message: "最高总持股必须在 1 到 20000 之间。",
        });
      }
      if (input.baseShares > input.maxShares) {
        ctx.addIssue({
          code: "custom",
          path: ["maxShares"],
          message: "最高总持股必须大于或等于底仓股数。",
        });
      }
      if (
        !Number.isInteger(input.entryCents) ||
        input.entryCents < 1 ||
        input.entryCents > 20000
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["entryCents"],
          message: "回落买入（美分）必须在 1 到 20000 之间。",
        });
      }
      if (
        !Number.isInteger(input.targetCents) ||
        input.targetCents < 1 ||
        input.targetCents > 20000
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["targetCents"],
          message: "反弹止盈（美分）必须在 1 到 20000 之间。",
        });
      }
      if (
        !Number.isFinite(input.costCents) ||
        input.costCents < 0 ||
        input.costCents > 1000
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["costCents"],
          message: "额外往返成本必须在 0 到 1000 美分之间。",
        });
      }
    }
  });

export function validateSetup(input: SetupInput): { ok: true } | FieldError {
  const parsed = setupSchema.safeParse({
    ...input,
    period: lockedPeriod(input.strategyId, input.period),
  });
  if (parsed.success) {
    return { ok: true };
  }
  const issue = parsed.error.issues[0];
  const field = String(issue?.path[0] ?? "strategyId");
  return {
    ok: false,
    field,
    message: issue?.message ?? "参数无效。",
  };
}

export function mapBackendField(field: string | undefined): string | null {
  if (!field) return null;
  const cleaned = field
    .replace(/^strategy\.params\./, "")
    .replace(/^data\./, "");
  const mapping: Record<string, string> = {
    label: "label",
    symbol: "symbol",
    period: "period",
    adjustment: "adjustment",
    upload_id: "uploadId",
    start: "start",
    end: "end",
    capital: "capital",
    fee_bps: "feeBps",
    slippage_bps: "slippageBps",
    fast: "fast",
    slow: "slow",
    allocation_pct: "allocationPct",
    stop_loss_pct: "stopLossPct",
    take_profit_pct: "takeProfitPct",
    base_shares: "baseShares",
    order_shares: "orderShares",
    max_shares: "maxShares",
    entry_cents: "entryCents",
    target_cents: "targetCents",
    cost_cents: "costCents",
    fill_rule: "fillRule",
  };
  return mapping[cleaned] ?? cleaned;
}

export function strategyParams(
  input: SetupInput,
): Record<string, number | string> {
  if (input.strategyId === "sma_cross") {
    return {
      fast: input.fast,
      slow: input.slow,
      allocation_pct: input.allocationPct,
      stop_loss_pct: input.stopLossPct,
      take_profit_pct: input.takeProfitPct,
    };
  }
  if (input.strategyId === "intraday_t") {
    return {
      base_shares: input.baseShares,
      order_shares: input.orderShares,
      max_shares: input.maxShares,
      entry_cents: input.entryCents,
      target_cents: input.targetCents,
      cost_cents: input.costCents,
      fill_rule: input.fillRule,
    };
  }
  return {};
}

export function setupFromJobConfig(
  current: SetupInput,
  config: Record<string, unknown> | undefined,
  label: string | null | undefined,
): SetupInput {
  if (!config) return current;
  const next: SetupInput = { ...current, label: label ?? "" };
  const data = config.data as Record<string, unknown> | undefined;
  if (data) {
    if (data.source === "upload") {
      next.source = "upload";
      if (typeof data.upload_id === "string") next.uploadId = data.upload_id;
    } else if (data.source === "futu") {
      next.source = "futu";
      if (typeof data.symbol === "string") next.symbol = data.symbol;
      if (data.adjustment === "qfq" || data.adjustment === "none") {
        next.adjustment = data.adjustment;
      }
    }
    if (data.period === "1d" || data.period === "5m") {
      next.period = data.period;
    }
  }
  if (typeof config.start === "string") next.start = config.start;
  if (typeof config.end === "string") next.end = config.end;
  if (typeof config.capital === "number") next.capital = config.capital;
  if (typeof config.fee_bps === "number") next.feeBps = config.fee_bps;
  if (typeof config.slippage_bps === "number") {
    next.slippageBps = config.slippage_bps;
  }
  const strategy = config.strategy as
    { id?: string; params?: Record<string, unknown> } | undefined;
  if (
    strategy?.id === "buy_hold" ||
    strategy?.id === "sma_cross" ||
    strategy?.id === "intraday_t"
  ) {
    next.strategyId = strategy.id;
    const params = strategy.params ?? {};
    if (strategy.id === "sma_cross") {
      if (typeof params.fast === "number") next.fast = params.fast;
      if (typeof params.slow === "number") next.slow = params.slow;
      if (typeof params.allocation_pct === "number") {
        next.allocationPct = params.allocation_pct;
      }
      if (typeof params.stop_loss_pct === "number") {
        next.stopLossPct = params.stop_loss_pct;
      }
      if (typeof params.take_profit_pct === "number") {
        next.takeProfitPct = params.take_profit_pct;
      }
    } else if (strategy.id === "intraday_t") {
      if (typeof params.base_shares === "number") {
        next.baseShares = params.base_shares;
      }
      if (typeof params.order_shares === "number") {
        next.orderShares = params.order_shares;
      }
      if (typeof params.max_shares === "number") {
        next.maxShares = params.max_shares;
      }
      if (typeof params.entry_cents === "number") {
        next.entryCents = params.entry_cents;
      }
      if (typeof params.target_cents === "number") {
        next.targetCents = params.target_cents;
      }
      if (typeof params.cost_cents === "number") {
        next.costCents = params.cost_cents;
      }
      if (params.fill_rule === "through" || params.fill_rule === "touch") {
        next.fillRule = params.fill_rule;
      }
    }
  }
  return next;
}
