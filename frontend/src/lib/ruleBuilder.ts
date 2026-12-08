import type { components } from "../api/schema";
import type { ParameterIssue, ParameterSchema } from "./parameterSchema";

export type Rule = components["schemas"]["RuleParameters"];
export type Indicator = components["schemas"]["Indicator"];
export type Group = components["schemas"]["ConditionGroup"];
export type Condition = components["schemas"]["RuleCondition"];
export type Operand = components["schemas"]["Operand"];
export type RuleNode = Group | Condition;

export const indicatorLabels: Record<Indicator["type"], string> = {
  sma: "SMA 简单均线",
  ema: "EMA 指数均线",
  rsi: "RSI",
  macd: "MACD",
  bollinger: "布林带",
  atr: "ATR",
  highest: "此前 N 根最高价",
  lowest: "此前 N 根最低价",
  close: "收盘价",
  open: "开盘价",
  volume: "成交量",
};

export function ruleLimits(schema: ParameterSchema) {
  return {
    indicators: schema.properties?.indicators?.maxItems ?? 16,
    depth: schema["x-max-depth"] ?? 3,
    conditions: schema["x-max-conditions"] ?? 32,
    children:
      schema.$defs?.ConditionGroup?.properties?.conditions?.maxItems ?? 16,
  };
}

export function conditionCount(group: Group): number {
  return group.conditions.reduce(
    (total, node) => total + (node.kind === "group" ? conditionCount(node) : 1),
    0,
  );
}

export function comparison(
  left: Operand,
  op: Condition["op"],
  right: Operand,
): Condition {
  return { kind: "comparison", left, op, right };
}

export function group(...conditions: RuleNode[]): Group {
  return { kind: "group", op: "and", conditions };
}

export function newComparison(indicators: Indicator[]): Condition {
  return comparison(
    indicators.length ? { indicator: indicators[0].name } : 0,
    ">",
    0,
  );
}

export function renameReference(
  root: Group,
  oldName: string,
  newName: string,
): Group {
  const rename = (operand: Operand): Operand =>
    typeof operand !== "number" && operand.indicator === oldName
      ? { indicator: newName }
      : operand;
  return {
    ...root,
    conditions: root.conditions.map((node) =>
      node.kind === "group"
        ? renameReference(node, oldName, newName)
        : { ...node, left: rename(node.left), right: rename(node.right) },
    ),
  };
}

export function validateRuleLinks(
  rule: Rule,
  schema: ParameterSchema,
): ParameterIssue | null {
  const limits = ruleLimits(schema);
  const names = new Set<string>();
  for (const [index, item] of rule.indicators.entries()) {
    const field = `indicators.${index}`;
    if (names.has(item.name))
      return { field: `${field}.name`, message: "指标名称不能重复。" };
    if (item.type === "macd" && item.fast >= item.slow) {
      return {
        field: `${field}.fast`,
        message: "MACD 快线周期必须小于慢线周期。",
      };
    }
    names.add(item.name);
  }

  let count = 0;
  function visit(
    root: Group,
    field: string,
    depth: number,
  ): ParameterIssue | null {
    if (depth > limits.depth)
      return { field, message: `条件组最多嵌套 ${limits.depth} 层。` };
    for (const [index, node] of root.conditions.entries()) {
      const path = `${field}.conditions.${index}`;
      if (node.kind === "group") {
        const error = visit(node, path, depth + 1);
        if (error) return error;
      } else {
        if (++count > limits.conditions) {
          return {
            field: path,
            message: `买入和卖出条件合计最多 ${limits.conditions} 条。`,
          };
        }
        for (const side of ["left", "right"] as const) {
          const operand = node[side];
          if (typeof operand !== "number" && !names.has(operand.indicator)) {
            return {
              field: `${path}.${side}`,
              message: `找不到指标 ${operand.indicator}。`,
            };
          }
        }
      }
    }
    return null;
  }

  return visit(rule.entry, "entry", 1) ?? visit(rule.exit, "exit", 1);
}

export function ruleTemplates(
  defaultRule: Rule,
): { name: string; rule: Rule }[] {
  const rsi = { indicator: "rsi14" };
  const close = { indicator: "close" };
  const macd = { indicator: "macd_line" };
  const signal = { indicator: "macd_signal" };
  return [
    { name: "双均线", rule: defaultRule },
    {
      name: "RSI 超卖反弹",
      rule: {
        ...defaultRule,
        indicators: [{ name: rsi.indicator, type: "rsi", period: 14 }],
        entry: group(comparison(rsi, "cross_up", 30)),
        exit: group(comparison(rsi, ">=", 70)),
      },
    },
    {
      name: "布林带突破",
      rule: {
        ...defaultRule,
        indicators: [
          { name: close.indicator, type: "close" },
          {
            name: "upper",
            type: "bollinger",
            component: "upper",
            period: 20,
            deviations: 2,
          },
          {
            name: "middle",
            type: "bollinger",
            component: "middle",
            period: 20,
            deviations: 2,
          },
        ],
        entry: group(comparison(close, "cross_up", { indicator: "upper" })),
        exit: group(comparison(close, "cross_down", { indicator: "middle" })),
      },
    },
    {
      name: "MACD 金叉",
      rule: {
        ...defaultRule,
        indicators: [
          {
            name: macd.indicator,
            type: "macd",
            component: "line",
            fast: 12,
            slow: 26,
            signal: 9,
          },
          {
            name: signal.indicator,
            type: "macd",
            component: "signal",
            fast: 12,
            slow: 26,
            signal: 9,
          },
        ],
        entry: group(comparison(macd, "cross_up", signal)),
        exit: group(comparison(macd, "cross_down", signal)),
      },
    },
  ];
}

// Each specialized editor supplements the catalog schema with its domain rules.
export const editorParameters: Record<
  string,
  {
    validate: (
      params: Record<string, unknown>,
      schema: ParameterSchema,
    ) => ParameterIssue | null;
    summary: (params: Record<string, unknown>) => string | null;
  }
> = {
  rule_builder: {
    validate: (params, schema) => validateRuleLinks(params as Rule, schema),
    summary: (params) => {
      const rule = params as Rule;
      if (!Array.isArray(rule.indicators) || !rule.entry || !rule.exit)
        return null;
      return `${rule.indicators.length} 个指标 · 买入 ${conditionCount(rule.entry)} 条 / 卖出 ${conditionCount(rule.exit)} 条`;
    },
  },
};
