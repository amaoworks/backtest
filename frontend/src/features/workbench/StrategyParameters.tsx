import {
  validateStrategyParams,
  type StrategyParams,
  type StrategySchema,
} from "../../lib/form";
import type { ParameterSchema } from "../../lib/parameterSchema";
import type { Rule } from "../../lib/ruleBuilder";
import { RuleBuilder } from "./RuleBuilder";

export function StrategyParameters({
  definition,
  params,
  onChange,
  error,
  wide = false,
}: {
  definition: StrategySchema;
  params: StrategyParams;
  onChange: (params: StrategyParams) => void;
  error: { field: string; message: string } | null;
  wide?: boolean;
}) {
  if (
    definition.editor === "rule_builder" &&
    definition.params_schema &&
    definition.default_params
  ) {
    const serverIssue =
      error &&
      /^(indicators|entry|exit|risk|sizing|version)(\.|$)/.test(error.field)
        ? error
        : null;
    return (
      <RuleBuilder
        value={params as Rule}
        defaultRule={definition.default_params as Rule}
        schema={definition.params_schema as ParameterSchema}
        error={validateStrategyParams(definition, params) ?? serverIssue}
        onChange={onChange}
        wide={wide}
      />
    );
  }

  if (!definition.params.length) return null;
  return (
    <div className={wide ? "param-grid param-grid-wide" : "param-grid"}>
      {definition.params.map((field) => {
        const value = params[field.key];
        const invalid = error?.field === field.key;
        return (
          <label className="field" key={field.key}>
            {field.label}
            {field.type === "enum" ? (
              <select
                aria-label={field.label}
                aria-invalid={invalid}
                value={String(value)}
                onChange={(event) =>
                  onChange({ ...params, [field.key]: event.target.value })
                }
              >
                {field.choices?.map((choice) => (
                  <option key={choice.value} value={choice.value}>
                    {choice.label}
                  </option>
                ))}
              </select>
            ) : (
              <input
                aria-label={field.label}
                aria-invalid={invalid}
                type="number"
                min={field.min ?? undefined}
                max={field.max ?? undefined}
                step={field.step ?? "any"}
                value={
                  typeof value === "number" && Number.isFinite(value)
                    ? value
                    : ""
                }
                onChange={(event) =>
                  onChange({
                    ...params,
                    [field.key]: event.target.valueAsNumber,
                  })
                }
              />
            )}
            {invalid && <span className="field-error">{error.message}</span>}
          </label>
        );
      })}
    </div>
  );
}
