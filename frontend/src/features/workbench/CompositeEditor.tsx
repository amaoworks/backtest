import { useId } from "react";
import {
  compositeTemplate,
  compositeTemplateLabels,
  defaultLegStrategy,
  legStrategyNames,
  newCompositeLeg,
  type CompositeLeg,
  type CompositeParams,
  type LegStrategy,
  type TTradeParams,
} from "../../lib/composite";
import type { StrategySchema } from "../../lib/form";
import type {
  ParameterIssue,
  ParameterSchema,
} from "../../lib/parameterSchema";
import type { Rule } from "../../lib/ruleBuilder";
import { ParameterFields } from "./ParameterFields";
import { RuleBuilder } from "./RuleBuilder";

function Choice<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (value: T) => void;
}) {
  return (
    <label className="field">
      {label}
      <select
        aria-label={label}
        value={value}
        onChange={(event) => onChange(event.target.value as T)}
      >
        {options.map(([code, title]) => (
          <option key={code} value={code}>
            {title}
          </option>
        ))}
      </select>
    </label>
  );
}

function Numeric({
  label,
  value,
  onChange,
  min,
  max,
  step = "any",
}: {
  label: string;
  value: number;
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
        min={min}
        max={max}
        step={step}
        value={Number.isFinite(value) ? value : ""}
        onChange={(event) => onChange(event.target.valueAsNumber)}
      />
    </label>
  );
}

function Toggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <label className="composite-toggle">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      {label}
    </label>
  );
}

const gateOptions = [
  ["always", "无门控"],
  ["above_prev_close", "高于前收"],
  ["below_prev_close", "低于前收"],
  ["above_session_open", "高于开盘"],
  ["below_session_open", "低于开盘"],
  ["above_sma", "高于均线"],
  ["below_sma", "低于均线"],
] as const;

const strategyOptions = Object.entries(legStrategyNames) as [
  LegStrategy["id"],
  string,
][];

function TTradeFields({
  value,
  onChange,
}: {
  value: TTradeParams;
  onChange: (value: TTradeParams) => void;
}) {
  return (
    <div className="composite-fields">
      <Choice
        label="触发模式"
        value={value.trigger_mode}
        options={[
          ["breakout_up", "上涨突破"],
          ["pullback", "回落挂单"],
        ]}
        onChange={(trigger_mode) => onChange({ ...value, trigger_mode })}
      />
      <Choice
        label="成交规则"
        value={value.fill_rule}
        options={[
          ["through", "穿价 1 美分"],
          ["touch", "触价即成交"],
        ]}
        onChange={(fill_rule) => onChange({ ...value, fill_rule })}
      />
      {(
        [
          ["entry_bps", "入场偏移（bps）", 0, 9900, "any"],
          ["target_bps", "止盈（bps）", 0, 9900, "any"],
          ["stop_bps", "止损（bps，0 关闭）", 0, 9900, "any"],
          ["expire_bars", "挂单超时（根）", 1, 500, 1],
          ["cost_cents", "每股往返附加成本（美分）", 0, 10000, "any"],
        ] as const
      ).map(([key, label, min, max, step]) => (
        <Numeric
          key={key}
          label={label}
          value={value[key]}
          min={min}
          max={max}
          step={step}
          onChange={(amount) => onChange({ ...value, [key]: amount })}
        />
      ))}
      <Toggle
        label="尾盘平仓（仅 5 分钟）"
        checked={value.eod_flatten}
        onChange={(eod_flatten) => onChange({ ...value, eod_flatten })}
      />
    </div>
  );
}

function LegStrategyFields({
  strategy,
  short,
  catalog,
  error,
  wide,
  onChange,
}: {
  strategy: LegStrategy;
  short: boolean;
  catalog: readonly StrategySchema[];
  error: ParameterIssue | null;
  wide: boolean;
  onChange: (strategy: LegStrategy) => void;
}) {
  if (strategy.id === "hold") return null;
  const defaults = defaultLegStrategy(strategy.id, catalog).params;
  if (strategy.id === "t_trade") {
    return (
      <TTradeFields
        value={{ ...(defaults as TTradeParams), ...strategy.params }}
        onChange={(params) => onChange({ id: "t_trade", params })}
      />
    );
  }
  const definition = catalog.find(({ id }) => id === strategy.id);
  if (!definition) return null;
  if (strategy.id === "rule_builder" && definition.params_schema) {
    return (
      <RuleBuilder
        value={strategy.params}
        defaultRule={defaults as Rule}
        schema={definition.params_schema as ParameterSchema}
        error={error}
        onChange={(params) => onChange({ id: "rule_builder", params })}
        wide={wide}
        showSizing={false}
        short={short}
      />
    );
  }
  return (
    <ParameterFields
      fields={definition.params.filter(({ key }) => key !== "allocation_pct")}
      params={{ ...defaults, ...strategy.params }}
      onChange={(params) => onChange({ ...strategy, params } as LegStrategy)}
      error={error}
      wide={wide}
    />
  );
}

function LegEditor({
  leg,
  index,
  catalog,
  error,
  wide,
  onChange,
  onRemove,
}: {
  leg: CompositeLeg;
  index: number;
  catalog: readonly StrategySchema[];
  error: ParameterIssue | null;
  wide: boolean;
  onChange: (patch: Partial<CompositeLeg>) => void;
  onRemove: (() => void) | null;
}) {
  const isShares = leg.allocation.type === "shares";
  const isSma = leg.gate === "above_sma" || leg.gate === "below_sma";
  return (
    <fieldset className="composite-leg">
      <legend>{leg.name.trim() || `策略腿 ${index + 1}`}</legend>
      <div className="composite-leg-toolbar">
        <div className="composite-leg-status">
          <span
            className={`tag ${leg.direction === "short" ? "composite-short" : ""}`}
          >
            {leg.direction === "short" ? "做空" : "做多"}
          </span>
          <span className="subline">
            {leg.role === "base" ? "底仓" : "叠加增强"} ·{" "}
            {legStrategyNames[leg.strategy.id]}
          </span>
        </div>
        <Toggle
          label="启用"
          checked={leg.enabled !== false}
          onChange={(enabled) => onChange({ enabled })}
        />
        <button
          type="button"
          className="btn-small"
          disabled={!onRemove}
          aria-label={`删除策略腿 ${index + 1}`}
          onClick={onRemove ?? undefined}
        >
          删除
        </button>
      </div>
      <div className="composite-fields">
        <label className="field">
          腿名称
          <input
            value={leg.name}
            maxLength={64}
            onChange={(event) => onChange({ name: event.target.value })}
          />
        </label>
        <label className="field">
          腿 ID
          <input
            value={leg.id}
            maxLength={48}
            autoCapitalize="none"
            spellCheck={false}
            onChange={(event) => onChange({ id: event.target.value })}
          />
        </label>
        <Choice
          label="角色"
          value={leg.role}
          options={[
            ["base", "底仓"],
            ["overlay", "叠加增强"],
          ]}
          onChange={(role) => onChange({ role })}
        />
        <Choice
          label="多空方向"
          value={leg.direction}
          options={[
            ["long", "做多"],
            ["short", "做空"],
          ]}
          onChange={(direction) => onChange({ direction })}
        />
        <Choice
          label="配额方式"
          value={leg.allocation.type}
          options={[
            ["shares", "固定股数"],
            ["cash_pct", "资金占比"],
          ]}
          onChange={(type) => onChange({ allocation: { type, value: 30 } })}
        />
        <Numeric
          label={isShares ? "固定股数" : "初始资金占比（%）"}
          min={isShares ? 1 : 0}
          max={isShares ? 1_000_000 : 100}
          step={isShares ? 1 : "any"}
          value={leg.allocation.value}
          onChange={(value) =>
            onChange({ allocation: { ...leg.allocation, value } })
          }
        />
        <Choice
          label="入场门控"
          value={leg.gate ?? "always"}
          options={gateOptions}
          onChange={(gate) => onChange({ gate })}
        />
        {isSma && (
          <Numeric
            label="门控均线周期"
            value={leg.sma_period ?? 20}
            min={1}
            max={500}
            step={1}
            onChange={(sma_period) => onChange({ sma_period })}
          />
        )}
        <Choice
          label="子策略"
          value={leg.strategy.id}
          options={strategyOptions}
          onChange={(id) =>
            onChange({ strategy: defaultLegStrategy(id, catalog) })
          }
        />
      </div>
      {leg.strategy.id !== "hold" && (
        <div className="composite-leg-parameters">
          <LegStrategyFields
            strategy={leg.strategy}
            short={leg.direction === "short"}
            catalog={catalog}
            error={error}
            wide={wide}
            onChange={(strategy) => onChange({ strategy })}
          />
        </div>
      )}
    </fieldset>
  );
}

export function CompositeEditor({
  value,
  defaults,
  catalog,
  error,
  onChange,
  wide,
}: {
  value: CompositeParams;
  defaults: CompositeParams;
  catalog: readonly StrategySchema[];
  error: ParameterIssue | null;
  onChange: (value: CompositeParams) => void;
  wide: boolean;
}) {
  const errorId = useId();
  const legIndex = /^(?:legs)\.(\d+)/.exec(error?.field ?? "")?.[1];
  return (
    <div
      className={`composite-editor${wide ? " composite-wide" : ""}`}
      role="group"
      aria-label="复合策略编辑器"
      aria-describedby={error ? errorId : undefined}
    >
      <div
        className="composite-templates"
        role="group"
        aria-label="复合策略模板"
      >
        {compositeTemplateLabels.map((template) => (
          <button
            key={template}
            type="button"
            className="btn-small"
            onClick={() =>
              onChange(compositeTemplate(template, defaults, catalog))
            }
          >
            {template}
          </button>
        ))}
      </div>
      <fieldset className="composite-settings">
        <legend>组合设置</legend>
        <div className="composite-fields">
          <Choice
            label="基准模式"
            value={value.benchmark_mode}
            options={[
              ["base_leg", "对齐底仓腿"],
              ["buy_hold", "买入持有"],
            ]}
            onChange={(benchmark_mode) =>
              onChange({ ...value, benchmark_mode })
            }
          />
          <Numeric
            label="初始保证金率（%）"
            min={50}
            max={200}
            value={value.initial_margin_pct}
            onChange={(initial_margin_pct) =>
              onChange({ ...value, initial_margin_pct })
            }
          />
          <Numeric
            label="年化融券费率（%）"
            min={0}
            max={50}
            value={value.borrow_fee_apr}
            onChange={(borrow_fee_apr) =>
              onChange({ ...value, borrow_fee_apr })
            }
          />
          <Toggle
            label="同根 K 线净额抵消"
            checked={value.netting}
            onChange={(netting) => onChange({ ...value, netting })}
          />
        </div>
      </fieldset>
      {error && (
        <p id={errorId} className="field-error" role="alert">
          {legIndex === undefined ? "" : `第 ${Number(legIndex) + 1} 条腿 · `}
          {error.message}
        </p>
      )}
      <div className="composite-leg-list">
        {value.legs.map((leg, index) => {
          const prefix = `legs.${index}.strategy.params.`;
          return (
            <LegEditor
              key={index}
              leg={leg}
              index={index}
              catalog={catalog}
              wide={wide}
              error={
                error?.field.startsWith(prefix)
                  ? { ...error, field: error.field.slice(prefix.length) }
                  : null
              }
              onChange={(patch) =>
                onChange({
                  ...value,
                  legs: value.legs.map((item, position) =>
                    position === index ? { ...item, ...patch } : item,
                  ),
                })
              }
              onRemove={
                value.legs.length > 1
                  ? () =>
                      onChange({
                        ...value,
                        legs: value.legs.filter(
                          (_, position) => position !== index,
                        ),
                      })
                  : null
              }
            />
          );
        })}
      </div>
      <div className="composite-add">
        <button
          type="button"
          className="btn-small"
          disabled={value.legs.length >= 6}
          onClick={() =>
            onChange({
              ...value,
              legs: [...value.legs, newCompositeLeg(value.legs)],
            })
          }
        >
          添加策略腿
        </button>
        <span className="muted">{value.legs.length} / 6 条腿</span>
      </div>
    </div>
  );
}
