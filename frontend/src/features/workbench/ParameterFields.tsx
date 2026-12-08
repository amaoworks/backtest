import type { StrategyParams, StrategySchema } from "../../lib/form";
import type { ParameterIssue } from "../../lib/parameterSchema";

export function ParameterFields({
  fields,
  params,
  onChange,
  error,
  wide = false,
}: {
  fields: StrategySchema["params"];
  params: StrategyParams;
  onChange: (params: StrategyParams) => void;
  error: ParameterIssue | null;
  wide?: boolean;
}) {
  if (!fields.length) return null;
  return (
    <div className={wide ? "param-grid param-grid-wide" : "param-grid"}>
      {fields.map((field) => {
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
