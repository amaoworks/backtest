import { useState } from "react";
import { api } from "../../api/client";
import type { HealthResponse } from "../../api/health";
import { describeJobError } from "../../lib/errors";
import { lockedPeriod, validateSetup, type SetupInput } from "../../lib/form";
import type { JobView, StrategySchema, SymbolInfo, UploadItem } from "./types";

const paramField: Record<string, keyof SetupInput> = {
  fast: "fast",
  slow: "slow",
  allocation_pct: "allocationPct",
  stop_loss_pct: "stopLossPct",
  take_profit_pct: "takeProfitPct",
  base_shares: "baseShares",
  order_shares: "orderShares",
  max_shares: "maxShares",
  entry_cents: "entryCents",
  target_cents: "targetCents",
  cost_cents: "costCents",
  fill_rule: "fillRule",
};

const stages: Record<string, string> = {
  fetching_data: "取数",
  validating: "校验",
  running_engine: "运行",
  saving: "保存",
};

export interface UploadMeta {
  symbol: string;
  timezone: string;
  timeSemantics: "bar_end" | "bar_start";
  adjustment: "qfq" | "none" | "unknown";
}

export function SetupPanel({
  form,
  onChange,
  strategies,
  uploads,
  health,
  job,
  submitting,
  message,
  fieldError,
  onSubmit,
  onUpload,
  onDeleteUpload,
  onCancelJob,
  onRerunJob,
}: {
  form: SetupInput;
  onChange: (next: SetupInput) => void;
  strategies: StrategySchema[];
  uploads: UploadItem[];
  health: HealthResponse | undefined;
  job: JobView | undefined;
  submitting: boolean;
  message: string;
  fieldError: { field: string; message: string } | null;
  onSubmit: () => void;
  onUpload: (file: File, meta: UploadMeta) => void;
  onDeleteUpload: (uploadId: string) => void;
  onCancelJob: (jobId: string) => void;
  onRerunJob: (jobId: string) => void;
}) {
  const [symbolNote, setSymbolNote] = useState<string>("");
  const [uploadMeta, setUploadMeta] = useState<UploadMeta>({
    symbol: form.symbol || "US.SPY",
    timezone: "America/New_York",
    timeSemantics: "bar_end",
    adjustment: "unknown",
  });

  const period = lockedPeriod(form.strategyId, form.period);
  const check = validateSetup({ ...form, period });
  const activeStrategy = strategies.find((item) => item.id === form.strategyId);
  const activeFieldError =
    fieldError ??
    (!check.ok ? { field: check.field, message: check.message } : null);

  function fieldHint(name: string) {
    if (!activeFieldError || activeFieldError.field !== name) return null;
    return <span className="field-error">{activeFieldError.message}</span>;
  }

  async function verifySymbol(code: string) {
    if (!/^US\.[A-Z][A-Z0-9.]{0,15}$/.test(code)) {
      setSymbolNote("");
      return;
    }
    try {
      const info = await api<SymbolInfo>(
        `/api/symbols/${encodeURIComponent(code)}`,
      );
      setSymbolNote(
        `${info.name}（${info.stock_type}${info.listing_date ? ` · 上市 ${info.listing_date}` : ""}）`,
      );
    } catch (error) {
      setSymbolNote(
        error instanceof Error ? error.message : "暂无法校验富途代码",
      );
    }
  }

  function statusLine(): string {
    if (!job) return "尚未运行";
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

  const opendDown = health !== undefined && health.opend.status !== "ok";

  return (
    <aside className="panel side" aria-labelledby="setup-title">
      <h2 id="setup-title">回测设置</h2>

      {opendDown && form.source === "futu" ? (
        <p className="notice" role="note">
          富途行情暂不可用，可使用 CSV 上传数据。
        </p>
      ) : null}

      <form
        className="setup-form"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <div className="setup-group">
          <h3>行情</h3>
          <label className="field">
            <span className="field-head">
              <span>任务标签</span>
              <em>可选</em>
            </span>
            <input
              aria-label="任务标签"
              maxLength={48}
              placeholder="例如 SPY 做 T 基线"
              value={form.label ?? ""}
              onChange={(event) =>
                onChange({ ...form, label: event.target.value })
              }
            />
            {fieldHint("label")}
          </label>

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
              <option value="futu">富途</option>
              <option value="upload">我的上传</option>
            </select>
          </label>

          {form.source === "futu" ? (
            <>
              <label className="field">
                代码
                <input
                  aria-label="代码"
                  value={form.symbol}
                  onChange={(event) =>
                    onChange({
                      ...form,
                      symbol: event.target.value.toUpperCase(),
                    })
                  }
                  onBlur={(event) =>
                    void verifySymbol(event.target.value.trim().toUpperCase())
                  }
                />
                {symbolNote ? (
                  <span className="subline">{symbolNote}</span>
                ) : null}
                {fieldHint("symbol")}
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
              {form.adjustment === "none" ? (
                <p className="subline warn-text">
                  不复权数据包含拆合股跳变，整股持仓结果可能失真。
                </p>
              ) : null}
            </>
          ) : (
            <div className="upload-box">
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
                            chosen?.period === "5m" || chosen?.period === "1d"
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
                      删除上传
                    </button>
                  ) : null}
                </div>
              ) : null}

              <label className="field">
                上传 CSV
                <input
                  aria-label="上传 CSV"
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    if (file) {
                      onUpload(file, {
                        ...uploadMeta,
                        symbol: uploadMeta.symbol || form.symbol || "US.SPY",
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
                      <option value="bar_end">K 线结束时间（默认）</option>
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
                  className="btn-link"
                  href="/sample-daily.csv"
                  download="sample-daily.csv"
                >
                  下载 CSV 示例
                </a>
              </div>
            </div>
          )}

          <label className="field">
            周期
            <select
              aria-label="周期"
              value={period}
              disabled={form.strategyId === "intraday_t"}
              onChange={(event) =>
                onChange({
                  ...form,
                  period: event.target.value as SetupInput["period"],
                })
              }
            >
              <option value="1d">日线</option>
              <option value="5m">5 分钟</option>
            </select>
            {fieldHint("period")}
          </label>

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
        </div>

        <div className="setup-group">
          <h3>策略</h3>
          <label className="field">
            策略
            <select
              aria-label="策略"
              value={form.strategyId}
              onChange={(event) =>
                onChange({
                  ...form,
                  strategyId: event.target.value as SetupInput["strategyId"],
                })
              }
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

          <div className="param-grid">
            {(activeStrategy?.params ?? []).map((param) => {
              const field = paramField[param.key];
              const value = field ? form[field] : param.default;
              return (
                <label className="field" key={param.key}>
                  {param.label}
                  {param.type === "enum" ? (
                    <select
                      aria-label={param.label}
                      value={String(value)}
                      onChange={(event) =>
                        field
                          ? onChange({ ...form, [field]: event.target.value })
                          : undefined
                      }
                    >
                      {(param.choices ?? []).map((choice) => (
                        <option key={choice.value} value={choice.value}>
                          {choice.label}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      aria-label={param.label}
                      type="number"
                      min={param.min}
                      max={param.max}
                      step={param.step}
                      value={Number(value)}
                      onChange={(event) =>
                        field
                          ? onChange({
                              ...form,
                              [field]: Number(event.target.value),
                            })
                          : undefined
                      }
                    />
                  )}
                  {field ? fieldHint(field) : null}
                </label>
              );
            })}
          </div>
        </div>

        <div className="setup-group">
          <h3>资金与执行</h3>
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

          <details>
            <summary>费用与滑点</summary>
            <p className="subline">1 基点 = 0.01%，按单边计。</p>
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
          </details>
        </div>

        <button
          className="primary submit-btn"
          type="submit"
          disabled={submitting || !check.ok}
        >
          {submitting ? "提交中…" : "运行回测"}
        </button>

        <p className="status" role="status">
          {message || statusLine()}
        </p>

        {job && (job.status === "queued" || job.status === "running") ? (
          <div className="toolbar">
            <button
              type="button"
              className="btn-small"
              onClick={() => onCancelJob(job.id)}
            >
              取消任务
            </button>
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
      </form>
    </aside>
  );
}
