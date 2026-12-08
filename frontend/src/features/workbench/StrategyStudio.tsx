import {
  calendarSpanDays,
  lockedPeriod,
  strategyParams,
  validateSetup,
  withStrategyParams,
  type SetupInput,
  type StrategySchema,
} from "../../lib/form";
import { StrategyParameters } from "./StrategyParameters";
import { StrategyPresets } from "./StrategyPresets";
import type { SavedStrategyItem } from "./types";

export function StrategyStudio({
  form,
  strategies,
  savedStrategies,
  activePresetId,
  fieldError,
  message,
  submitting,
  onChange,
  onSaveStrategy,
  onUpdateStrategy,
  onApplyStrategy,
  onDeleteStrategy,
  onShareStrategy,
  onUnshareStrategy,
  onOpenPlaza,
  onRunAndInspect,
}: {
  form: SetupInput;
  strategies: StrategySchema[];
  savedStrategies: SavedStrategyItem[];
  activePresetId: string | null;
  fieldError: { field: string; message: string } | null;
  message: string;
  submitting: boolean;
  onChange: (next: SetupInput) => void;
  onSaveStrategy: (name: string, description: string) => Promise<void>;
  onUpdateStrategy: (
    id: string,
    name: string,
    description: string,
  ) => Promise<void>;
  onApplyStrategy: (preset: SavedStrategyItem) => void;
  onDeleteStrategy: (id: string) => Promise<void>;
  onShareStrategy: (preset: SavedStrategyItem) => Promise<void>;
  onUnshareStrategy: (sharedId: string) => Promise<void>;
  onOpenPlaza: () => void;
  onRunAndInspect: () => void;
}) {
  const activeStrategy = strategies.find((item) => item.id === form.strategyId);
  const period = lockedPeriod(activeStrategy, form.period);
  const check = validateSetup(form, activeStrategy);
  const activeFieldError =
    fieldError ??
    (!check.ok ? { field: check.field, message: check.message } : null);
  const spanDays = calendarSpanDays(form.start, form.end);
  const maxDays = period === "5m" ? 366 : 7300;
  const spanExceeded = spanDays !== null && spanDays > maxDays;

  return (
    <div className="studio-layout" aria-label="策略工坊">
      <aside className="studio-rail">
        <div className="rail-section">
          <div className="rail-head">
            <h2>内置策略</h2>
            <span className="tag">{strategies.length}</span>
          </div>
          <div
            className="strategy-list"
            role="listbox"
            aria-label="内置策略目录"
          >
            {strategies.map((item) => {
              const isActive = item.id === form.strategyId;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={isActive}
                  className={`strategy-item ${isActive ? "active" : ""}`}
                  onClick={() => onChange({ ...form, strategyId: item.id })}
                >
                  <div className="strategy-item-top">
                    <strong>{item.name}</strong>
                    <span className="period-tags">
                      {item.periods.map((p) => (
                        <span key={p} className="tag">
                          {p}
                        </span>
                      ))}
                    </span>
                  </div>
                  <span className="strategy-item-desc">{item.description}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="rail-section">
          {message ? (
            <p className="notice" role="status">
              {message}
            </p>
          ) : null}
          <StrategyPresets
            form={form}
            strategies={strategies}
            presets={savedStrategies}
            activePresetId={activePresetId}
            disabled={!check.ok}
            onSaveNew={onSaveStrategy}
            onUpdateExisting={onUpdateStrategy}
            onApply={onApplyStrategy}
            onDelete={onDeleteStrategy}
            onShare={onShareStrategy}
            onUnshare={onUnshareStrategy}
            onOpenPlaza={onOpenPlaza}
          />
        </div>
      </aside>

      <section className="studio-main">
        {activeStrategy ? (
          <>
            <div className="studio-header">
              <div>
                <div className="studio-title-row">
                  <h2>{activeStrategy.name}</h2>
                  {activeStrategy.periods.map((p) => (
                    <span key={p} className="tag">
                      {p === "1d" ? "日线" : "5 分钟"}
                    </span>
                  ))}
                  {activeStrategy.editor === "rule_builder" ? (
                    <span className="tag tag-accent">可视化无代码规则</span>
                  ) : null}
                  {activeStrategy.editor === "composite" ? (
                    <span className="tag tag-accent">多腿组合 · 支持做空</span>
                  ) : null}
                </div>
                <p className="subline">{activeStrategy.description}</p>
              </div>
              <div className="toolbar">
                <span className="subline num">
                  {form.source === "futu" ? form.symbol : "本地 CSV"} · {period}{" "}
                  · {form.start} ~ {form.end}
                </span>
                <button
                  type="button"
                  className="primary"
                  disabled={submitting || !check.ok || spanExceeded}
                  onClick={onRunAndInspect}
                >
                  {submitting ? "提交中…" : "运行回测并查看图表"}
                </button>
              </div>
            </div>

            <div className="studio-body">
              {activeStrategy.params.length === 0 && !activeStrategy.editor ? (
                <div className="empty-inline">
                  <p className="muted">
                    该策略无需额外参数。将在回测区间第一根 K
                    线开盘全仓买入并持有至区间结束，常作为基准参照。
                  </p>
                </div>
              ) : (
                <StrategyParameters
                  catalog={strategies}
                  period={period}
                  definition={activeStrategy}
                  params={strategyParams(form, activeStrategy)}
                  onChange={(params) =>
                    onChange(withStrategyParams(form, params))
                  }
                  error={activeFieldError}
                  wide
                />
              )}
            </div>
          </>
        ) : (
          <div className="studio-body">
            <p className="muted">正在加载策略目录…</p>
          </div>
        )}
      </section>
    </div>
  );
}
