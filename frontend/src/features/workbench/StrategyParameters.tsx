import {
  validateStrategyParams,
  type StrategyParams,
  type Period,
  type StrategySchema,
} from "../../lib/form";
import type { CompositeParams } from "../../lib/composite";
import type { ParameterSchema } from "../../lib/parameterSchema";
import type { Rule } from "../../lib/ruleBuilder";
import { CompositeEditor } from "./CompositeEditor";
import { ParameterFields } from "./ParameterFields";
import { RuleBuilder } from "./RuleBuilder";

export function StrategyParameters({
  definition,
  params,
  onChange,
  error,
  wide = false,
  catalog,
  period,
}: {
  definition: StrategySchema;
  params: StrategyParams;
  onChange: (params: StrategyParams) => void;
  error: { field: string; message: string } | null;
  wide?: boolean;
  catalog: readonly StrategySchema[];
  period: Period;
}) {
  if (definition.editor === "composite" && definition.default_params) {
    const serverIssue =
      error &&
      /^(legs|version|benchmark_mode|netting|initial_margin_pct|borrow_fee_apr)(\.|$)/.test(
        error.field,
      )
        ? error
        : null;
    return (
      <CompositeEditor
        value={params as CompositeParams}
        defaults={definition.default_params as CompositeParams}
        catalog={catalog}
        error={
          validateStrategyParams(definition, params, period) ?? serverIssue
        }
        onChange={onChange}
        wide={wide}
      />
    );
  }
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

  return (
    <ParameterFields
      fields={definition.params}
      params={params}
      error={error}
      onChange={onChange}
      wide={wide}
    />
  );
}
