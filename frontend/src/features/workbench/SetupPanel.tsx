import { useState } from "react";
import type { HealthResponse } from "../../api/health";
import { describeJobError } from "../../lib/errors";
import {
  calendarSpanDays,
  dateRangePreset,
  lockedPeriod,
  strategyParams,
  validateSetup,
  withStrategyParams,
  type DatePresetKey,
  type SetupInput,
  type StrategySchema,
} from "../../lib/form";
import { StrategyParameters } from "./StrategyParameters";
import { StrategyPresets } from "./StrategyPresets";
import { SymbolPicker } from "./SymbolPicker";
import type {
  JobView,
  SavedStrategyItem,
  UploadItem,
  WatchlistItem,
} from "./types";

export type SetupTab = "market" | "strategy" | "capital";

const stageSteps = [
  { key: "fetching_data", label: "取数" },
  { key: "validating", label: "校验" },
  { key: "running_engine", label: "运行" },
  { key: "saving", label: "保存" },
] as const;

const stages: Record<string, string> = Object.fromEntries(
  stageSteps.map((step) => [step.key, step.label]),
);

const datePresets: {
  key: DatePresetKey;
  label: string;
  dailyOnly?: boolean;
}[] = [
  { key: "1m", label: "近1月" },
  { key: "3m", label: "近3月" },
  { key: "6m", label: "近6月" },
  { key: "ytd", label: "今年" },
  { key: "1y", label: "近1年" },
  { key: "3y", label: "近3年", dailyOnly: true },
];

export interface UploadMeta {
  symbol: string;
  timezone: string;
  timeSemantics: "bar_end" | "bar_start";
  adjustment: "qfq" | "none" | "unknown";
}

export function SetupPanel({
  form,
  activeTab,
  onTabChange,
  onChange,
  strategies,
  savedStrategies,
  activePresetId,
  watchlist,
  uploads,
  health,
  job,
  submitting,
  message,
  fieldError,
  onOpenStudio,
  onSubmit,
  onUpload,
  onDeleteUpload,
  onImportSymbols,
  onDeleteSymbol,
  onSaveStrategy,
  onUpdateStrategy,
  onApplyStrategy,
  onDeleteStrategy,
  onShareStrategy,
  onUnshareStrategy,
  onOpenPlaza,
  onCancelJob,
  onRerunJob,
}: {
  form: SetupInput;
  activeTab: SetupTab;
  onTabChange: (tab: SetupTab) => void;
  onChange: (next: SetupInput) => void;
  strategies: StrategySchema[];
  savedStrategies: SavedStrategyItem[];
  activePresetId: string | null;
  watchlist: WatchlistItem[];
  uploads: UploadItem[];
  health: HealthResponse | undefined;
  job: JobView | undefined;
  submitting: boolean;
  message: string;
  fieldError: { field: string; message: string } | null;
  onOpenStudio: () => void;
  onSubmit: () => void;
  onUpload: (file: File, meta: UploadMeta) => void;
  onDeleteUpload: (uploadId: string) => void;
  onImportSymbols: (codes: string[]) => Promise<void>;
  onDeleteSymbol: (code: string) => Promise<void>;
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
  onCancelJob: (jobId: string) => void;
  onRerunJob: (jobId: string) => void;
}) {
  const [dragging, setDragging] = useState(false);
  const [uploadMeta, setUploadMeta] = useState<UploadMeta>({
    symbol: form.symbol || "US.SPY",
    timezone: "America/New_York",
    timeSemantics: "bar_end",
    adjustment: "unknown",
  });

  const activeStrategy = strategies.find((item) => item.id === form.strategyId);
  const period = lockedPeriod(activeStrategy, form.period);
  const check = validateSetup(form, activeStrategy);
  const activeFieldError =
    fieldError ??
    (!check.ok ? { field: check.field, message: check.message } : null);
  const spanDays = calendarSpanDays(form.start, form.end);
  const maxDays = period === "5m" ? 366 : 7300;
  const spanExceeded = spanDays !== null && spanDays > maxDays;

  function fieldHint(name: string) {
    if (!activeFieldError || activeFieldError.field !== name) return null;
    return <span className="field-error">{activeFieldError.message}</span>;
  }

  function statusLine(): string {
    if (!job) return "就绪";
    if (job.status === "queued") {
      return `排队（第 ${job.queue_position ?? "-"} 位）`;
    }
    if (job.status === "running") {
      return `运行中：${stages[job.stage ?? ""] ?? "运行"}`;
    }
    if (job.status === "failed") {
      return job.error?.message ?? "失败";
    }
    if (job.status === "canceled") return "已取消";
    return "完成";
  }

  const failedGuidance =
    job?.status === "failed"
      ? describeJobError(job.error?.code, job.error?.message, job.id)
      : null;

  const quoteOnline = health?.futu.status === "ok";
  const quoteDown = health !== undefined && !quoteOnline;
  const isBusy =
    job !== undefined && (job.status === "queued" || job.status === "running");
  const currentStageIndex = stageSteps.findIndex(
    (step) => step.key === job?.stage,
  );

  const marketHasError =
    spanExceeded ||
    (activeFieldError !== null &&
      ["symbol", "uploadId", "period", "start", "end", "label"].includes(
        activeFieldError.field,
      ));
  const capitalHasError =
    activeFieldError !== null &&
    ["capital", "feeBps", "slippageBps"].includes(activeFieldError.field);
  const strategyHasError =
    activeFieldError !== null && !marketHasError && !capitalHasError;

  return (
    <aside className="inspector-rail" aria-labelledby="setup-title">
      <div className="inspector-head">
        <h2 id="setup-title">回测配置</h2>
        <span className="kbd-hint" title="快捷提交">
          Ctrl+Enter
        </span>
      </div>

      <div className="inspector-tabs" role="tablist" aria-label="配置分类">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "market"}
          className={`inspector-tab ${activeTab === "market" ? "active" : ""}`}
          onClick={() => onTabChange("market")}
        >
          行情{marketHasError ? <i className="err-dot" /> : null}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "strategy"}
          className={`inspector-tab ${activeTab === "strategy" ? "active" : ""}`}
          onClick={() => onTabChange("strategy")}
        >
          策略{strategyHasError ? <i className="err-dot" /> : null}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "capital"}
          className={`inspector-tab ${activeTab === "capital" ? "active" : ""}`}
          onClick={() => onTabChange("capital")}
        >
          资金{capitalHasError ? <i className="err-dot" /> : null}
        </button>
      </div>

      <form
        className="inspector-form"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
        onKeyDown={(event) => {
          if (
            (event.ctrlKey || event.metaKey) &&
            event.key === "Enter" &&
            !submitting &&
            check.ok &&
            !spanExceeded
          ) {
            event.preventDefault();
            onSubmit();
          }
        }}
      >
        <div className="inspector-scroll">
          {quoteDown && form.source === "futu" ? (
            <div className="notice notice-row" role="note">
              <span>在线行情离线，可切到 CSV 上传回测。</span>
              <button
                type="button"
                className="btn-small"
                onClick={() => {
                  onChange({ ...form, source: "upload" });
                  onTabChange("market");
                }}
              >
                切到 CSV
              </button>
            </div>
          ) : null}

          {activeTab === "market" ? (
            <div className="inspector-section">
              <label className="field">
                数据源
                <select
                  aria-label="数据源"
                  value={form.source}
                  onChange={(event) =>
                    onChange({
                      ...form,
                      source: event.target.value as SetupInput["source"],
                    })
                  }
                >
                  <option value="futu">在线行情</option>
                  <option value="upload">我的上传</option>
                </select>
              </label>

              {form.source === "futu" ? (
                <>
                  <SymbolPicker
                    value={form.symbol}
                    watchlist={watchlist}
                    quoteOnline={quoteOnline}
                    error={
                      activeFieldError?.field === "symbol"
                        ? activeFieldError.message
                        : null
                    }
                    onChange={(code) => onChange({ ...form, symbol: code })}
                    onImportSymbols={onImportSymbols}
                    onDeleteSymbol={onDeleteSymbol}
                  />

                  <div className="pair">
                    <label className="field">
                      周期
                      <select
                        aria-label="周期"
                        value={period}
                        disabled={activeStrategy?.periods.length === 1}
                        onChange={(event) =>
                          onChange({
                            ...form,
                            period: event.target.value as SetupInput["period"],
                          })
                        }
                      >
                        <option
                          value="1d"
                          disabled={
                            activeStrategy &&
                            !activeStrategy.periods.includes("1d")
                          }
                        >
                          日线
                        </option>
                        <option
                          value="5m"
                          disabled={
                            activeStrategy &&
                            !activeStrategy.periods.includes("5m")
                          }
                        >
                          5 分钟
                        </option>
                      </select>
                      {fieldHint("period")}
                    </label>

                    <label className="field">
                      复权
                      <select
                        aria-label="复权"
                        value={form.adjustment}
                        onChange={(event) =>
                          onChange({
                            ...form,
                            adjustment: event.target
                              .value as SetupInput["adjustment"],
                          })
                        }
                      >
                        <option value="qfq">前复权</option>
                        <option value="none">不复权</option>
                      </select>
                    </label>
                  </div>
                  {form.adjustment === "none" ? (
                    <p className="subline warn-text">
                      不复权数据包含拆合股跳变，整股持仓结果可能失真。
                    </p>
                  ) : null}
                </>
              ) : (
                <>
                  <div
                    className={`upload-box ${dragging ? "dragging" : ""}`}
                    onDragOver={(event) => {
                      event.preventDefault();
                      setDragging(true);
                    }}
                    onDragLeave={() => setDragging(false)}
                    onDrop={(event) => {
                      event.preventDefault();
                      setDragging(false);
                      const file = event.dataTransfer.files?.[0];
                      if (file) {
                        onUpload(file, {
                          ...uploadMeta,
                          symbol: uploadMeta.symbol || form.symbol || "US.SPY",
                        });
                      }
                    }}
                  >
                    {uploads.length > 0 ? (
                      <div className="upload-select-row">
                        <label className="field">
                          已上传文件
                          <select
                            aria-label="已上传文件"
                            value={form.uploadId}
                            onChange={(event) => {
                              const chosen = uploads.find(
                                (item) => item.id === event.target.value,
                              );
                              onChange({
                                ...form,
                                uploadId: event.target.value,
                                period:
                                  chosen?.period === "5m" ||
                                  chosen?.period === "1d"
                                    ? chosen.period
                                    : form.period,
                                start: chosen?.first_date ?? form.start,
                                end: chosen?.last_date ?? form.end,
                              });
                            }}
                          >
                            <option value="">请选择已上传行情</option>
                            {uploads.map((item) => (
                              <option key={item.id} value={item.id}>
                                {item.symbol} · {item.period} ·{" "}
                                {item.filename ?? item.id} ({item.first_date}~
                                {item.last_date})
                              </option>
                            ))}
                          </select>
                        </label>
                        {form.uploadId ? (
                          <button
                            type="button"
                            className="btn-small"
                            onClick={() => onDeleteUpload(form.uploadId)}
                          >
                            删除
                          </button>
                        ) : null}
                      </div>
                    ) : null}

                    <label className="field">
                      <span className="field-head">
                        <span>上传 CSV</span>
                        <em>支持拖拽</em>
                      </span>
                      <input
                        aria-label="上传 CSV"
                        type="file"
                        accept=".csv,text/csv"
                        onChange={(event) => {
                          const file = event.target.files?.[0];
                          if (file) {
                            onUpload(file, {
                              ...uploadMeta,
                              symbol:
                                uploadMeta.symbol || form.symbol || "US.SPY",
                            });
                          }
                        }}
                      />
                      {fieldHint("uploadId")}
                    </label>

                    <details className="upload-meta">
                      <summary>上传元数据（标的 / 时区 / 时间语义）</summary>
                      <div className="pair">
                        <label className="field">
                          标的代码
                          <input
                            aria-label="上传标的代码"
                            value={uploadMeta.symbol}
                            onChange={(event) =>
                              setUploadMeta({
                                ...uploadMeta,
                                symbol: event.target.value.toUpperCase(),
                              })
                            }
                          />
                        </label>
                        <label className="field">
                          时区
                          <input
                            aria-label="上传时区"
                            value={uploadMeta.timezone}
                            onChange={(event) =>
                              setUploadMeta({
                                ...uploadMeta,
                                timezone: event.target.value,
                              })
                            }
                          />
                        </label>
                      </div>
                      <div className="pair">
                        <label className="field">
                          时间语义
                          <select
                            aria-label="时间语义"
                            value={uploadMeta.timeSemantics}
                            onChange={(event) =>
                              setUploadMeta({
                                ...uploadMeta,
                                timeSemantics: event.target.value as
                                  "bar_end" | "bar_start",
                              })
                            }
                          >
                            <option value="bar_end">
                              K 线结束时间（默认）
                            </option>
                            <option value="bar_start">K 线开始时间</option>
                          </select>
                        </label>
                        <label className="field">
                          复权口径
                          <select
                            aria-label="上传复权口径"
                            value={uploadMeta.adjustment}
                            onChange={(event) =>
                              setUploadMeta({
                                ...uploadMeta,
                                adjustment: event.target.value as
                                  "qfq" | "none" | "unknown",
                              })
                            }
                          >
                            <option value="unknown">未知</option>
                            <option value="qfq">前复权</option>
                            <option value="none">不复权</option>
                          </select>
                        </label>
                      </div>
                    </details>

                    <div className="toolbar">
                      <a
                        className="btn-link btn-small"
                        href="/sample-daily.csv"
                        download="sample-daily.csv"
                      >
                        下载 CSV 示例
                      </a>
                    </div>
                  </div>

                  <label className="field">
                    周期
                    <select
                      aria-label="周期"
                      value={period}
                      disabled={activeStrategy?.periods.length === 1}
                      onChange={(event) =>
                        onChange({
                          ...form,
                          period: event.target.value as SetupInput["period"],
                        })
                      }
                    >
                      <option
                        value="1d"
                        disabled={
                          activeStrategy &&
                          !activeStrategy.periods.includes("1d")
                        }
                      >
                        日线
                      </option>
                      <option
                        value="5m"
                        disabled={
                          activeStrategy &&
                          !activeStrategy.periods.includes("5m")
                        }
                      >
                        5 分钟
                      </option>
                    </select>
                    {fieldHint("period")}
                  </label>
                </>
              )}

              <div className="field">
                <span>快捷区间</span>
                <div className="range-presets" aria-label="快捷日期区间">
                  {datePresets
                    .filter((preset) => !preset.dailyOnly || period === "1d")
                    .map((preset) => (
                      <button
                        key={preset.key}
                        type="button"
                        className="pill-btn"
                        onClick={() => {
                          const next = dateRangePreset(preset.key);
                          onChange({
                            ...form,
                            start: next.start,
                            end: next.end,
                          });
                        }}
                      >
                        {preset.label}
                      </button>
                    ))}
                </div>
              </div>

              <div className="pair">
                <label className="field">
                  开始
                  <input
                    aria-label="开始"
                    type="date"
                    value={form.start}
                    onChange={(event) =>
                      onChange({ ...form, start: event.target.value })
                    }
                  />
                  {fieldHint("start")}
                </label>
                <label className="field">
                  结束
                  <input
                    aria-label="结束"
                    type="date"
                    value={form.end}
                    onChange={(event) =>
                      onChange({ ...form, end: event.target.value })
                    }
                  />
                  {fieldHint("end")}
                </label>
              </div>
              {spanDays !== null ? (
                <p className={`subline ${spanExceeded ? "warn-text" : ""}`}>
                  已选 {spanDays} 个自然日（{period} 上限 {maxDays} 天）
                  {spanExceeded ? "，超出上限" : ""}
                </p>
              ) : null}

              <label className="field">
                <span className="field-head">
                  <span>任务标签</span>
                  <em>可选</em>
                </span>
                <input
                  aria-label="任务标签"
                  maxLength={48}
                  placeholder="例如 SPY 双均线基线"
                  value={form.label ?? ""}
                  onChange={(event) =>
                    onChange({ ...form, label: event.target.value })
                  }
                />
                {fieldHint("label")}
              </label>
            </div>
          ) : null}

          {activeTab === "strategy" ? (
            <div className="inspector-section">
              <div className="field-head">
                <span className="section-caption">策略选择与参数</span>
                <button
                  type="button"
                  className="link-btn"
                  onClick={onOpenStudio}
                >
                  展开策略工坊 ↗
                </button>
              </div>

              <label className="field">
                策略
                <select
                  aria-label="策略"
                  value={form.strategyId}
                  disabled={!strategies.length}
                  onChange={(event) => {
                    const selected = strategies.find(
                      (item) => item.id === event.target.value,
                    );
                    if (selected)
                      onChange({ ...form, strategyId: selected.id });
                  }}
                >
                  {strategies.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>

              {activeStrategy ? (
                <p className="subline">{activeStrategy.description}</p>
              ) : null}

              {fieldHint("strategyId")}

              {activeStrategy && (
                <StrategyParameters
                  catalog={strategies}
                  period={period}
                  definition={activeStrategy}
                  params={strategyParams(form, activeStrategy)}
                  onChange={(params) =>
                    onChange(withStrategyParams(form, params))
                  }
                  error={activeFieldError}
                />
              )}

              <div className="divider" />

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
          ) : null}

          {activeTab === "capital" ? (
            <div className="inspector-section">
              <label className="field">
                <span className="field-head">
                  <span>初始资金</span>
                  <em>美元</em>
                </span>
                <input
                  aria-label="初始资金"
                  type="number"
                  min={1}
                  max={1000000000}
                  step={0.01}
                  value={form.capital}
                  onChange={(event) =>
                    onChange({ ...form, capital: Number(event.target.value) })
                  }
                />
                {fieldHint("capital")}
              </label>

              <div className="divider" />

              <div className="field-head">
                <span className="section-caption">费用与滑点</span>
                <span className="subline">1 bp = 0.01%（单边）</span>
              </div>

              <div className="pair">
                <label className="field">
                  <span className="field-head">
                    <span>费率</span>
                    <em>bp</em>
                  </span>
                  <input
                    aria-label="费率"
                    type="number"
                    min={0}
                    max={100}
                    step={0.1}
                    value={form.feeBps}
                    onChange={(event) =>
                      onChange({ ...form, feeBps: Number(event.target.value) })
                    }
                  />
                  {fieldHint("feeBps")}
                </label>
                <label className="field">
                  <span className="field-head">
                    <span>滑点</span>
                    <em>bp</em>
                  </span>
                  <input
                    aria-label="滑点"
                    type="number"
                    min={0}
                    max={100}
                    step={0.1}
                    value={form.slippageBps}
                    onChange={(event) =>
                      onChange({
                        ...form,
                        slippageBps: Number(event.target.value),
                      })
                    }
                  />
                  {fieldHint("slippageBps")}
                </label>
              </div>
            </div>
          ) : null}
        </div>

        <div className="inspector-footer">
          {!check.ok && activeFieldError ? (
            <p className="field-error">{activeFieldError.message}</p>
          ) : null}

          <button
            className="primary submit-btn"
            type="submit"
            disabled={submitting || !check.ok || spanExceeded}
          >
            {submitting ? "提交中…" : "运行回测"}
          </button>

          <p className="status" role="status">
            {message || statusLine()}
          </p>

          {isBusy && job ? (
            <div className="progress-box">
              <div className="step-track" aria-label="任务执行阶段">
                {stageSteps.map((step, index) => {
                  const done =
                    job.status === "running" &&
                    currentStageIndex >= 0 &&
                    index < currentStageIndex;
                  const active =
                    job.status === "running" && index === currentStageIndex;
                  return (
                    <span
                      key={step.key}
                      className={`step-node ${done ? "done" : ""} ${active ? "active" : ""}`}
                    >
                      {step.label}
                    </span>
                  );
                })}
              </div>
              <div className="toolbar">
                <button
                  type="button"
                  className="btn-small"
                  onClick={() => onCancelJob(job.id)}
                >
                  取消任务
                </button>
              </div>
            </div>
          ) : null}

          {failedGuidance && job ? (
            <div className="error-card" role="alert">
              <strong>{failedGuidance.title}</strong>
              <p>建议：{failedGuidance.action}</p>
              {failedGuidance.canRetry ? (
                <button
                  type="button"
                  className="btn-small"
                  onClick={() => onRerunJob(job.id)}
                >
                  重试
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      </form>
    </aside>
  );
}
