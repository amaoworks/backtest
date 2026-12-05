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

export function normalizeUsSymbol(raw: string): string {
  const cleaned = raw.trim().toUpperCase();
  if (!cleaned) return "";
  return cleaned.startsWith("US.") ? cleaned : `US.${cleaned}`;
}

export function strategyDisplayName(
  strategyId: string | null | undefined,
): string {
  switch (strategyId) {
    case "buy_hold":
      return "买入持有";
    case "sma_cross":
      return "双均线交叉";
    case "intraday_t":
      return "日内做 T";
    default:
      return strategyId || "未知策略";
  }
}

export function parseSymbolBatch(raw: string): string[] {
  return raw
    .split(/[\s,，;；\n\r]+/)
    .map((token) => token.trim())
    .filter(Boolean);
}

export function calendarSpanDays(start: string, end: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end)) {
    return null;
  }
  const s = Date.parse(`${start}T00:00:00Z`);
  const e = Date.parse(`${end}T00:00:00Z`);
  if (!Number.isFinite(s) || !Number.isFinite(e) || s > e) return null;
  return Math.round((e - s) / 86_400_000) + 1;
}

export type DatePresetKey = "1m" | "3m" | "6m" | "ytd" | "1y" | "3y";

function formatIsoDate(date: Date): string {
  const y = date.getUTCFullYear();
  const m = String(date.getUTCMonth() + 1).padStart(2, "0");
  const d = String(date.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function dateRangePreset(
  preset: DatePresetKey,
  now: Date = new Date(),
): { start: string; end: string } {
  // Default end date to yesterday UTC so intraday/daily bars are closed.
  const end = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - 1),
  );
  const start = new Date(end.getTime());
  switch (preset) {
    case "1m":
      start.setUTCMonth(start.getUTCMonth() - 1);
      break;
    case "3m":
      start.setUTCMonth(start.getUTCMonth() - 3);
      break;
    case "6m":
      start.setUTCMonth(start.getUTCMonth() - 6);
      break;
    case "ytd":
      start.setUTCMonth(0, 1);
      break;
    case "1y":
      start.setUTCFullYear(start.getUTCFullYear() - 1);
      break;
    case "3y":
      start.setUTCFullYear(start.getUTCFullYear() - 3);
      break;
  }
  return { start: formatIsoDate(start), end: formatIsoDate(end) };
}

export function presetSummary(
  strategyId: StrategyId,
  params: Record<string, number | string>,
): string {
  if (strategyId === "sma_cross") {
    const parts = [`MA ${params.fast ?? 10}/${params.slow ?? 30}`];
    if (Number(params.allocation_pct ?? 100) !== 100) {
      parts.push(`仓位 ${params.allocation_pct}%`);
    }
    if (Number(params.stop_loss_pct ?? 0) > 0) {
      parts.push(`止损 ${params.stop_loss_pct}%`);
    }
    if (Number(params.take_profit_pct ?? 0) > 0) {
      parts.push(`止盈 ${params.take_profit_pct}%`);
    }
    return parts.join(" · ");
  }
  if (strategyId === "intraday_t") {
    return `底仓 ${params.base_shares ?? 100} · 买-${params.entry_cents ?? 6}¢ / 卖+${params.target_cents ?? 13}¢`;
  }
  return "首根开盘全仓持有";
}

export function suggestPresetName(input: SetupInput): string {
  if (input.label?.trim()) return input.label.trim();
  if (input.strategyId === "sma_cross") {
    return `双均线 ${input.fast}/${input.slow}`;
  }
  if (input.strategyId === "intraday_t") {
    return `做 T ${input.entryCents}¢/${input.targetCents}¢`;
  }
  return "买入持有";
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

const jobConfigSchema = z.object({
  data: z
    .object({
      source: z.enum(["futu", "upload"]).optional(),
      upload_id: z.string().nullable().optional(),
      symbol: z.string().nullable().optional(),
      period: z.enum(["1d", "5m"]).optional(),
      adjustment: z.string().nullable().optional(),
    })
    .optional(),
  start: z.string().optional(),
  end: z.string().optional(),
  capital: z.number().optional(),
  fee_bps: z.number().optional(),
  slippage_bps: z.number().optional(),
  strategy: z
    .object({
      id: z.enum(["buy_hold", "sma_cross", "intraday_t"]).optional(),
      params: z
        .object({
          fast: z.number().optional(),
          slow: z.number().optional(),
          allocation_pct: z.number().optional(),
          stop_loss_pct: z.number().optional(),
          take_profit_pct: z.number().optional(),
          base_shares: z.number().optional(),
          order_shares: z.number().optional(),
          max_shares: z.number().optional(),
          entry_cents: z.number().optional(),
          target_cents: z.number().optional(),
          cost_cents: z.number().optional(),
          fill_rule: z.enum(["through", "touch"]).optional(),
        })
        .optional(),
    })
    .optional(),
});

export function setupFromJobConfig(
  current: SetupInput,
  config: Record<string, unknown> | undefined,
  label: string | null | undefined,
): SetupInput {
  const parsed = jobConfigSchema.safeParse(config);
  if (!parsed.success) return current;
  const { data, strategy, ...rest } = parsed.data;
  const params = strategy?.params;
  return {
    ...current,
    label: label ?? "",
    source: data?.source ?? current.source,
    uploadId: data?.upload_id ?? current.uploadId,
    symbol: data?.symbol ?? current.symbol,
    period: data?.period ?? current.period,
    adjustment:
      data?.adjustment === "qfq" || data?.adjustment === "none"
        ? data.adjustment
        : current.adjustment,
    start: rest.start ?? current.start,
    end: rest.end ?? current.end,
    capital: rest.capital ?? current.capital,
    feeBps: rest.fee_bps ?? current.feeBps,
    slippageBps: rest.slippage_bps ?? current.slippageBps,
    strategyId: strategy?.id ?? current.strategyId,
    fast: params?.fast ?? current.fast,
    slow: params?.slow ?? current.slow,
    allocationPct: params?.allocation_pct ?? current.allocationPct,
    stopLossPct: params?.stop_loss_pct ?? current.stopLossPct,
    takeProfitPct: params?.take_profit_pct ?? current.takeProfitPct,
    baseShares: params?.base_shares ?? current.baseShares,
    orderShares: params?.order_shares ?? current.orderShares,
    maxShares: params?.max_shares ?? current.maxShares,
    entryCents: params?.entry_cents ?? current.entryCents,
    targetCents: params?.target_cents ?? current.targetCents,
    costCents: params?.cost_cents ?? current.costCents,
    fillRule: params?.fill_rule ?? current.fillRule,
  };
}
