import { z } from "zod";

import type { components } from "../api/schema";
import {
  multipleOf,
  validateParameterSchema,
  type ParameterSchema,
  type ParameterIssue,
} from "./parameterSchema";
import { compositeSummary, validateComposite } from "./composite";
import { editorParameters as ruleEditors } from "./ruleBuilder";

export type StrategyId = components["schemas"]["StrategyId"];
export type StrategySchema = components["schemas"]["CatalogStrategy"];
export type Period = components["schemas"]["Period"];
export type StrategyParams = Record<string, unknown>;

const editorParameters: Record<
  string,
  {
    validate: (
      params: StrategyParams,
      schema: ParameterSchema,
      period?: Period,
    ) => ParameterIssue | null;
    summary: (params: StrategyParams) => string | null;
  }
> = {
  ...ruleEditors,
  composite: { validate: validateComposite, summary: compositeSummary },
};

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
  paramsByStrategy: Partial<Record<StrategyId, StrategyParams>>;
}

export interface FieldError {
  ok: false;
  field: string;
  message: string;
}

export function lockedPeriod(
  strategy: StrategySchema | undefined,
  period: Period,
): Period {
  return strategy?.periods.includes(period)
    ? period
    : (strategy?.periods[0] ?? period);
}

export function normalizeUsSymbol(raw: string): string {
  const cleaned = raw.trim().toUpperCase();
  if (!cleaned) return "";
  return cleaned.startsWith("US.") ? cleaned : `US.${cleaned}`;
}

export function strategyDisplayName(
  catalog: readonly StrategySchema[],
  strategyId: string | null | undefined,
): string {
  return (
    catalog.find((item) => item.id === strategyId)?.name ??
    (strategyId || "未知策略")
  );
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
  definition: StrategySchema | undefined,
  params: StrategyParams,
): string {
  if (!definition) return "";
  const customSummary =
    definition.editor && editorParameters[definition.editor]?.summary(params);
  if (customSummary) return customSummary;
  if (definition.summary) {
    const defaults = defaultParams(definition);
    const values = { ...defaults, ...params };
    return definition.summary
      .filter(
        (part) =>
          !part.omit_default ||
          values[part.omit_default] !== defaults[part.omit_default],
      )
      .map((part) => formatParams(part.text, values))
      .join(" · ");
  }
  return (
    definition.params
      .map((field) => {
        const value = params[field.key] ?? field.default;
        const label = field.choices?.find(
          (choice) => choice.value === value,
        )?.label;
        return `${field.label} ${label ?? String(value)}`;
      })
      .join(" · ") || definition.description
  );
}

function formatParams(template: string, values: StrategyParams): string {
  return template.replace(/\{(\w+)\}/g, (_, key: string) =>
    String(values[key] ?? ""),
  );
}

export function suggestPresetName(
  input: SetupInput,
  definition: StrategySchema | undefined,
): string {
  if (input.label?.trim()) return input.label.trim();
  return definition?.preset_name
    ? formatParams(definition.preset_name, strategyParams(input, definition))
    : (definition?.name ?? input.strategyId);
}

function defaultParams(definition: StrategySchema | undefined): StrategyParams {
  return (
    definition?.default_params ??
    Object.fromEntries(
      definition?.params.map((param) => [param.key, param.default]) ?? [],
    )
  );
}

export function strategyParams(
  input: SetupInput,
  definition: StrategySchema | undefined,
): StrategyParams {
  return {
    ...defaultParams(definition),
    ...input.paramsByStrategy[input.strategyId],
  };
}

export function withStrategyParams(
  input: SetupInput,
  params: StrategyParams,
): SetupInput {
  return {
    ...input,
    paramsByStrategy: { ...input.paramsByStrategy, [input.strategyId]: params },
  };
}

const comparisons: Record<string, (left: number, right: number) => boolean> = {
  "<": (left, right) => left < right,
  "<=": (left, right) => left <= right,
  ">": (left, right) => left > right,
  ">=": (left, right) => left >= right,
};

export function validateStrategyParams(
  definition: StrategySchema,
  params: StrategyParams,
  period?: Period,
): FieldError | null {
  if (definition.params_schema) {
    const schema = definition.params_schema as ParameterSchema;
    const issue =
      validateParameterSchema(schema, params) ??
      (definition.editor
        ? editorParameters[definition.editor]?.validate(params, schema, period)
        : null);
    if (issue) return { ok: false, ...issue };
  }
  for (const field of definition.params) {
    const value = params[field.key];
    const invalid =
      field.type === "enum"
        ? !field.choices?.some((choice) => choice.value === value)
        : typeof value !== "number" ||
          !Number.isFinite(value) ||
          (field.type === "integer" && !Number.isInteger(value)) ||
          (field.min != null && value < field.min) ||
          (field.max != null && value > field.max) ||
          (field.step != null && !multipleOf(value, field.step));
    if (invalid) {
      const message =
        field.type === "enum"
          ? `请选择有效的${field.label}。`
          : `${field.label}必须在 ${field.min} 到 ${field.max} 之间，步长为 ${field.step}。`;
      return { ok: false, field: field.key, message };
    }
  }
  for (const rule of definition.rules) {
    const match = /^(\w+) (<=|>=|<|>) (\w+)$/.exec(rule.expr);
    if (!match) continue;
    const [, left, operator, right] = match;
    const a = params[left];
    const b = params[right];
    if (
      typeof a === "number" &&
      typeof b === "number" &&
      !comparisons[operator](a, b)
    ) {
      return { ok: false, field: left, message: rule.message };
    }
  }
  return null;
}

const executionSchema = z.object({
  capital: z
    .number("请输入有效的初始资金。")
    .refine(
      (value) => Number.isFinite(value) && value >= 1 && value <= 1_000_000_000,
      "初始资金必须在 1 和 1000000000 之间。",
    ),
  feeBps: z
    .number("请输入有效的费率。")
    .refine(
      (value) => Number.isFinite(value) && value >= 0 && value <= 100,
      "费率必须在 0 和 100 个基点之间。",
    ),
  slippageBps: z
    .number("请输入有效的滑点。")
    .refine(
      (value) => Number.isFinite(value) && value >= 0 && value <= 100,
      "滑点必须在 0 和 100 个基点之间。",
    ),
});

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
    ...executionSchema.shape,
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
        message: "请输入美股代码，例如 US.SPY。",
      });
    }
    if (input.source === "upload" && !input.uploadId) {
      ctx.addIssue({
        code: "custom",
        path: ["uploadId"],
        message: "请选择上传的行情。",
      });
    }
  });

export function validateStrategySetup(
  input: SetupInput,
  definition: StrategySchema | undefined,
): FieldError | null {
  if (!definition)
    return { ok: false, field: "strategyId", message: "策略目录不可用。" };
  const period = lockedPeriod(definition, input.period);
  if (!definition.periods.includes(period))
    return { ok: false, field: "period", message: "该策略不支持当前周期。" };
  const parsed = executionSchema.safeParse(input);
  if (!parsed.success) {
    const issue = parsed.error.issues[0];
    return { ok: false, field: String(issue.path[0]), message: issue.message };
  }
  for (const [field, value, step, label] of [
    ["capital", input.capital, 0.01, "初始资金"],
    ["feeBps", input.feeBps, 0.1, "费率"],
    ["slippageBps", input.slippageBps, 0.1, "滑点"],
  ] as const) {
    if (!multipleOf(value, step))
      return { ok: false, field, message: `${label}的步长必须为 ${step}。` };
  }
  return validateStrategyParams(
    definition,
    strategyParams(input, definition),
    period,
  );
}

export function validateSetup(
  input: SetupInput,
  definition: StrategySchema | undefined,
): { ok: true } | FieldError {
  if (!definition)
    return { ok: false, field: "strategyId", message: "策略目录不可用。" };
  const parsed = setupSchema.safeParse({
    ...input,
    period: lockedPeriod(definition, input.period),
  });
  if (parsed.success) {
    return (
      validateStrategyParams(
        definition,
        strategyParams(input, definition),
        lockedPeriod(definition, input.period),
      ) ?? {
        ok: true,
      }
    );
  }
  const issue = parsed.error.issues[0];
  return {
    ok: false,
    field: String(issue?.path[0] ?? "strategyId"),
    message: issue?.message ?? "参数无效。",
  };
}

export function mapBackendField(field: string | undefined): string | null {
  if (!field) return null;
  const cleaned = field
    .replace(/^strategy\.(?:[^.]+\.)?params\.?/, "")
    .replace(/^data\./, "");
  const mapping: Record<string, string> = {
    upload_id: "uploadId",
    fee_bps: "feeBps",
    slippage_bps: "slippageBps",
    strategy: "strategyId",
  };
  return mapping[cleaned] ?? (cleaned || "strategyId");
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
      id: z.string().optional(),
      params: z.record(z.string(), z.unknown()).optional(),
    })
    .optional(),
});

export function setupFromJobConfig(
  current: SetupInput,
  config: Record<string, unknown> | undefined,
  label: string | null | undefined,
  catalog: readonly StrategySchema[],
): SetupInput {
  const parsed = jobConfigSchema.safeParse(config);
  if (!parsed.success) return current;
  const { data, strategy, ...rest } = parsed.data;
  const strategyId = catalog.find((item) => item.id === strategy?.id)?.id;
  const restored: SetupInput = {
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
    strategyId: strategyId ?? current.strategyId,
  };
  return strategyId
    ? withStrategyParams(restored, strategy?.params ?? {})
    : restored;
}
