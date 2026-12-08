import type { TradeScope } from "./types";

export function TradeScopeControl({
  scope,
  onChange,
  labels,
  label,
}: {
  scope: TradeScope;
  onChange: (scope: TradeScope) => void;
  labels: Record<TradeScope, string>;
  label: string;
}) {
  return (
    <div className="seg-group" role="group" aria-label={label}>
      {(["portfolio", "legs"] as const).map((value) => (
        <button
          key={value}
          type="button"
          className="seg-btn"
          aria-pressed={scope === value}
          onClick={() => onChange(value)}
        >
          {labels[value]}
        </button>
      ))}
    </div>
  );
}
