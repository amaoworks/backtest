import { useId } from "react";
import type {
  ParameterIssue,
  ParameterSchema,
} from "../../lib/parameterSchema";
import {
  conditionCount,
  group,
  newComparison,
  renameReference,
  ruleLimits,
  ruleTemplates,
  type Condition,
  type Group,
  type Indicator,
  type Operand,
  type Rule,
  type RuleNode,
} from "../../lib/ruleBuilder";

const indicatorLabels: Record<Indicator["type"], string> = {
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

const operators: Record<Condition["op"], string> = {
  ">": "大于 >",
  "<": "小于 <",
  ">=": "大于等于 ≥",
  "<=": "小于等于 ≤",
  cross_up: "上穿",
  cross_down: "下穿",
};

function newIndicator(type: Indicator["type"], name: string): Indicator {
  switch (type) {
    case "close":
    case "open":
    case "volume":
      return { type, name };
    case "macd":
      return { type, name, component: "line", fast: 12, slow: 26, signal: 9 };
    case "bollinger":
      return { type, name, component: "upper", period: 20, deviations: 2 };
    default:
      return { type, name, period: 14 };
  }
}

function NumberField({
  label,
  ariaLabel = label,
  value,
  onChange,
  min,
  max,
  step = 1,
}: {
  label: string;
  ariaLabel?: string;
  value: number | null | undefined;
  onChange: (value: number) => void;
  min?: number;
  max?: number;
  step?: number | "any";
}) {
  return (
    <label className="field">
      {label}
      <input
        type="number"
        aria-label={ariaLabel}
        min={min}
        max={max}
        step={step}
        value={value != null && Number.isFinite(value) ? value : ""}
        onChange={(event) => onChange(event.target.valueAsNumber)}
      />
    </label>
  );
}

function IndicatorEditor({
  item,
  label,
  onChange,
  onRemove,
}: {
  item: Indicator;
  label: string;
  onChange: (item: Indicator) => void;
  onRemove: () => void;
}) {
  return (
    <fieldset className="rule-card">
      <legend>{label}</legend>
      <div className="pair">
        <label className="field">
          名称
          <input
            aria-label={`${label} 名称`}
            value={item.name}
            maxLength={24}
            onChange={(event) =>
              onChange({ ...item, name: event.target.value })
            }
          />
        </label>
        <label className="field">
          类型
          <select
            aria-label={`${label} 类型`}
            value={item.type}
            onChange={(event) =>
              onChange(
                newIndicator(
                  event.target.value as Indicator["type"],
                  item.name,
                ),
              )
            }
          >
            {Object.entries(indicatorLabels).map(([type, name]) => (
              <option key={type} value={type}>
                {name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {"period" in item && (
        <NumberField
          label="周期"
          ariaLabel={`${label} 周期`}
          value={item.period}
          min={item.type === "bollinger" ? 2 : 1}
          max={500}
          onChange={(period) => onChange({ ...item, period })}
        />
      )}
      {item.type === "macd" && (
        <>
          <label className="field">
            MACD 分量
            <select
              aria-label={`${label} MACD 分量`}
              value={item.component}
              onChange={(event) =>
                onChange({
                  ...item,
                  component: event.target.value as typeof item.component,
                })
              }
            >
              <option value="line">MACD 线</option>
              <option value="signal">信号线</option>
              <option value="hist">柱状差值</option>
            </select>
          </label>
          <div className="pair">
            <NumberField
              label="快线周期"
              ariaLabel={`${label} 快线周期`}
              value={item.fast}
              min={1}
              max={499}
              onChange={(fast) => onChange({ ...item, fast })}
            />
            <NumberField
              label="慢线周期"
              ariaLabel={`${label} 慢线周期`}
              value={item.slow}
              min={2}
              max={500}
              onChange={(slow) => onChange({ ...item, slow })}
            />
          </div>
          <NumberField
            label="信号线周期"
            ariaLabel={`${label} 信号线周期`}
            value={item.signal}
            min={1}
            max={500}
            onChange={(signal) => onChange({ ...item, signal })}
          />
        </>
      )}
      {item.type === "bollinger" && (
        <div className="pair">
          <label className="field">
            布林带轨道
            <select
              aria-label={`${label} 布林带轨道`}
              value={item.component}
              onChange={(event) =>
                onChange({
                  ...item,
                  component: event.target.value as typeof item.component,
                })
              }
            >
              <option value="upper">上轨</option>
              <option value="middle">中轨</option>
              <option value="lower">下轨</option>
            </select>
          </label>
          <NumberField
            label="标准差倍数"
            ariaLabel={`${label} 标准差倍数`}
            value={item.deviations}
            min={0.1}
            max={10}
            step={0.1}
            onChange={(deviations) => onChange({ ...item, deviations })}
          />
        </div>
      )}
      <button
        type="button"
        className="btn-small"
        aria-label={`删除${label}`}
        onClick={onRemove}
      >
        删除指标
      </button>
    </fieldset>
  );
}

function OperandField({
  label,
  ariaLabel,
  value,
  names,
  onChange,
}: {
  label: string;
  ariaLabel: string;
  value: Operand;
  names: string[];
  onChange: (operand: Operand) => void;
}) {
  const number = typeof value === "number";
  return (
    <div className="rule-operand">
      <label className="field">
        {label}
        <select
          aria-label={ariaLabel}
          value={number ? "number" : `ref:${value.indicator}`}
          onChange={(event) => {
            const selected = event.target.value;
            onChange(
              selected === "number" ? 0 : { indicator: selected.slice(4) },
            );
          }}
        >
          <option value="number">数值</option>
          {!number && !names.includes(value.indicator) && (
            <option value={`ref:${value.indicator}`}>
              找不到 {value.indicator}
            </option>
          )}
          {names.map((name) => (
            <option key={name} value={`ref:${name}`}>
              {name || "未命名指标"}
            </option>
          ))}
        </select>
      </label>
      {number && (
        <NumberField
          label="数值"
          ariaLabel={`${ariaLabel}数值`}
          value={value}
          step="any"
          onChange={onChange}
        />
      )}
    </div>
  );
}

function GroupEditor({
  title,
  value,
  indicators,
  onChange,
  onRemove,
  depth,
  limits,
  allowCondition,
}: {
  title: string;
  value: Group;
  indicators: Indicator[];
  onChange: (group: Group) => void;
  onRemove?: () => void;
  depth: number;
  limits: ReturnType<typeof ruleLimits>;
  allowCondition: boolean;
}) {
  const names = Array.from(
    new Set(indicators.map((indicator) => indicator.name)),
  );
  const full = value.conditions.length >= limits.children;
  const replace = (index: number, child: RuleNode) =>
    onChange({
      ...value,
      conditions: value.conditions.map((node, position) =>
        position === index ? child : node,
      ),
    });
  const remove = (index: number) =>
    onChange({
      ...value,
      conditions: value.conditions.filter((_, position) => position !== index),
    });
  const append = (child: RuleNode) =>
    onChange({ ...value, conditions: [...value.conditions, child] });

  return (
    <fieldset className={depth === 1 ? "rule-section" : "rule-card"}>
      <legend>{title}</legend>
      <label className="field">
        组合方式
        <select
          aria-label={`${title}组合方式`}
          value={value.op}
          onChange={(event) =>
            onChange({ ...value, op: event.target.value as Group["op"] })
          }
        >
          <option value="and">全部满足（AND）</option>
          <option value="or">任一满足（OR）</option>
        </select>
      </label>
      {value.conditions.map((node, index) => {
        const label = `${title}第 ${index + 1} 项`;
        return node.kind === "group" ? (
          <GroupEditor
            key={index}
            title={`${label}子组`}
            value={node}
            indicators={indicators}
            onChange={(child) => replace(index, child)}
            onRemove={() => remove(index)}
            depth={depth + 1}
            limits={limits}
            allowCondition={allowCondition}
          />
        ) : (
          <fieldset className="rule-card" key={index}>
            <legend>条件 {index + 1}</legend>
            <div className="pair">
              <OperandField
                label="左侧"
                ariaLabel={`${label}左侧`}
                names={names}
                value={node.left}
                onChange={(left) => replace(index, { ...node, left })}
              />
              <OperandField
                label="右侧"
                ariaLabel={`${label}右侧`}
                names={names}
                value={node.right}
                onChange={(right) => replace(index, { ...node, right })}
              />
            </div>
            <label className="field">
              运算符
              <select
                aria-label={`${label}运算符`}
                value={node.op}
                onChange={(event) =>
                  replace(index, {
                    ...node,
                    op: event.target.value as Condition["op"],
                  })
                }
              >
                {Object.entries(operators).map(([op, name]) => (
                  <option key={op} value={op}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="btn-small"
              aria-label={`删除${label}`}
              onClick={() => remove(index)}
            >
              删除条件
            </button>
          </fieldset>
        );
      })}
      <div className="toolbar">
        <button
          type="button"
          className="btn-small"
          aria-label={`${title}添加条件`}
          disabled={full || !allowCondition}
          onClick={() => append(newComparison(indicators))}
        >
          添加条件
        </button>
        {depth < limits.depth && (
          <button
            type="button"
            className="btn-small"
            aria-label={`${title}添加条件组`}
            disabled={full || !allowCondition}
            onClick={() => append(group(newComparison(indicators)))}
          >
            添加条件组
          </button>
        )}
        {onRemove && (
          <button
            type="button"
            className="btn-small"
            onClick={onRemove}
            aria-label={`删除${title}`}
          >
            删除组
          </button>
        )}
      </div>
    </fieldset>
  );
}

const sectionNames: Record<string, string> = {
  indicators: "指标",
  entry: "买入条件",
  exit: "卖出条件",
  sizing: "仓位",
  risk: "风控",
};

export function RuleBuilder({
  value,
  defaultRule,
  schema,
  error,
  onChange,
  wide = false,
  showSizing = true,
  short = false,
}: {
  value: Rule;
  defaultRule: Rule;
  schema: ParameterSchema;
  error: ParameterIssue | null;
  onChange: (value: Rule) => void;
  wide?: boolean;
  showSizing?: boolean;
  short?: boolean;
}) {
  const errorId = useId();
  const limits = ruleLimits(schema);
  const totalConditions =
    conditionCount(value.entry) + conditionCount(value.exit);
  const allowCondition = totalConditions < limits.conditions;
  const errorSection = error?.field.split(".")[0] ?? "";
  const shares = value.sizing.type === "shares";
  const labels = short
    ? { ...sectionNames, entry: "入场条件（卖空）", exit: "出场条件（买回）" }
    : sectionNames;

  function updateIndicator(index: number, indicator: Indicator) {
    const original = value.indicators[index];
    const unique =
      value.indicators.filter(({ name }) => name === original.name).length ===
      1;
    const rename = unique && indicator.name !== original.name;
    onChange({
      ...value,
      indicators: value.indicators.map((item, position) =>
        position === index ? indicator : item,
      ),
      entry: rename
        ? renameReference(value.entry, original.name, indicator.name)
        : value.entry,
      exit: rename
        ? renameReference(value.exit, original.name, indicator.name)
        : value.exit,
    });
  }

  function addIndicator() {
    const names = new Set(value.indicators.map(({ name }) => name));
    let index = 1;
    while (names.has(`indicator${index}`)) index += 1;
    onChange({
      ...value,
      indicators: [
        ...value.indicators,
        newIndicator("close", `indicator${index}`),
      ],
    });
  }

  const indicatorsSection = (
    <fieldset className="rule-section">
      <legend>
        指标 ({value.indicators.length}/{limits.indicators})
      </legend>
      {value.indicators.map((item, index) => (
        <IndicatorEditor
          key={index}
          label={`指标 ${index + 1}`}
          item={item}
          onChange={(indicator) => updateIndicator(index, indicator)}
          onRemove={() =>
            onChange({
              ...value,
              indicators: value.indicators.filter((_, i) => i !== index),
            })
          }
        />
      ))}
      <button
        type="button"
        className="btn-small"
        disabled={value.indicators.length >= limits.indicators}
        onClick={addIndicator}
      >
        添加指标
      </button>
    </fieldset>
  );

  const logicAndRisk = (
    <>
      {(["entry", "exit"] as const).map((side) => (
        <GroupEditor
          key={side}
          title={labels[side]}
          value={value[side]}
          indicators={value.indicators}
          onChange={(next) => onChange({ ...value, [side]: next })}
          depth={1}
          limits={limits}
          allowCondition={allowCondition}
        />
      ))}
      <div className={wide ? "rule-risk-grid" : "rule-stack"}>
        {showSizing && (
          <fieldset className="rule-section">
            <legend>仓位</legend>
            <label className="field">
              仓位方式
              <select
                aria-label="仓位方式"
                value={value.sizing.type}
                onChange={(event) =>
                  onChange({
                    ...value,
                    sizing:
                      event.target.value === "shares"
                        ? { type: "shares", value: 1 }
                        : { type: "cash_pct", value: 100 },
                  })
                }
              >
                <option value="cash_pct">可用现金百分比</option>
                <option value="shares">固定股数</option>
              </select>
            </label>
            <NumberField
              label={shares ? "固定买入股数" : "可用现金投入（%）"}
              value={value.sizing.value}
              min={1}
              max={shares ? 1_000_000 : 100}
              step={shares ? 1 : 0.1}
              onChange={(amount) =>
                onChange({
                  ...value,
                  sizing: { ...value.sizing, value: amount },
                })
              }
            />
          </fieldset>
        )}
        <fieldset className="rule-section">
          <legend>风控</legend>
          <div className="pair">
            <NumberField
              label="止损（%）"
              value={value.risk.stop_loss_pct}
              min={0}
              max={99}
              step={0.1}
              onChange={(stop_loss_pct) =>
                onChange({ ...value, risk: { ...value.risk, stop_loss_pct } })
              }
            />
            <NumberField
              label="止盈（%）"
              value={value.risk.take_profit_pct}
              min={0}
              max={500}
              step={0.1}
              onChange={(take_profit_pct) =>
                onChange({
                  ...value,
                  risk: { ...value.risk, take_profit_pct },
                })
              }
            />
          </div>
          <div className="pair">
            <NumberField
              label="追踪止损（%）"
              value={value.risk.trailing_stop_pct}
              min={0}
              max={99}
              step={0.1}
              onChange={(trailing_stop_pct) =>
                onChange({
                  ...value,
                  risk: { ...value.risk, trailing_stop_pct },
                })
              }
            />
            <NumberField
              label="最大持仓 K 线数"
              value={value.risk.max_holding_bars}
              min={1}
              max={50_000}
              onChange={(bars) =>
                onChange({
                  ...value,
                  risk: {
                    ...value.risk,
                    max_holding_bars: Number.isNaN(bars) ? null : bars,
                  },
                })
              }
            />
          </div>
          <p className="subline">百分比填 0 或最大持仓留空可关闭对应风控。</p>
        </fieldset>
      </div>
    </>
  );

  return (
    <div
      className={wide ? "rule-builder rule-builder-wide" : "rule-builder"}
      role="group"
      aria-label="规则构建器"
      aria-describedby={error ? errorId : undefined}
    >
      <div className="rule-templates-bar">
        <span className="subline">预设模板</span>
        <div className="toolbar" role="group" aria-label="规则模板">
          {ruleTemplates(defaultRule).map((template) => (
            <button
              className="pill-btn"
              type="button"
              key={template.name}
              onClick={() => onChange(template.rule)}
            >
              {template.name}
            </button>
          ))}
        </div>
        <span className="subline num rule-quota">
          指标 {value.indicators.length}/{limits.indicators} · 条件{" "}
          {totalConditions}/{limits.conditions}
        </span>
      </div>
      <div id={errorId} aria-live="polite">
        {error && (
          <p className="field-error">
            {labels[errorSection] ? `${labels[errorSection]}：` : ""}
            {error.message}
          </p>
        )}
      </div>
      {wide ? (
        <div className="rule-wide-grid">
          <div className="rule-wide-col">{indicatorsSection}</div>
          <div className="rule-wide-col">{logicAndRisk}</div>
        </div>
      ) : (
        <>
          {indicatorsSection}
          {logicAndRisk}
        </>
      )}
    </div>
  );
}
