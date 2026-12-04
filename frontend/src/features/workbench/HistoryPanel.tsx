import { useState } from "react";
import { overlayCompatibility, type CompareSide } from "../../lib/compare";
import {
  drawdownPercent,
  formatDateTimeEt,
  percent,
  signedMoney,
  tone,
} from "../../lib/time";
import type { JobView } from "./types";

const statusLabels: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  canceled: "已取消",
};

export function HistoryPanel({
  items,
  hasMore,
  loadingMore,
  currentJobId,
  currentSide,
  currentNetPnl,
  referenceId,
  referenceReason,
  onOpen,
  onToggleReference,
  onUseTemplate,
  onRerun,
  onCancel,
  onDelete,
  onLoadMore,
}: {
  items: JobView[];
  hasMore: boolean;
  loadingMore: boolean;
  currentJobId: string | null;
  currentSide: CompareSide;
  currentNetPnl: number | null;
  referenceId: string | null;
  referenceReason: string | null;
  onOpen: (jobId: string) => void;
  onToggleReference: (jobId: string | null) => void;
  onUseTemplate: (job: JobView) => void;
  onRerun: (jobId: string) => void;
  onCancel: (jobId: string) => void;
  onDelete: (jobId: string) => void;
  onLoadMore: () => void;
}) {
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const referenceJob = items.find((item) => item.id === referenceId);

  return (
    <section className="panel" aria-labelledby="history-title">
      <div className="panel-head">
        <div>
          <h2 id="history-title">实验对比与历史</h2>
          <p className="subline">
            相同行情版本、区间与初始资金的结果可叠加对比；所有时间均为美东时间（ET）。
          </p>
        </div>
      </div>

      {referenceJob?.summary && currentNetPnl !== null ? (
        <div className="comparison" data-testid="compare-summary">
          #当前{" "}
          <strong className={`num ${tone(currentNetPnl)}`}>
            {signedMoney(currentNetPnl)}
          </strong>{" "}
          · #参考（{referenceJob.label || referenceJob.strategy}）{" "}
          <strong className={`num ${tone(referenceJob.summary.netPnl)}`}>
            {signedMoney(referenceJob.summary.netPnl)}
          </strong>{" "}
          · 策略期末净盈亏相差{" "}
          <strong
            className={`num ${tone(currentNetPnl - referenceJob.summary.netPnl)}`}
          >
            {signedMoney(currentNetPnl - referenceJob.summary.netPnl)}
          </strong>
        </div>
      ) : null}

      {referenceReason ? <p role="status">{referenceReason}</p> : null}

      <div className="scroll" tabIndex={0} aria-label="历史回测列表">
        <table>
          <thead>
            <tr>
              <th>标签 / 策略</th>
              <th>标的 · 周期</th>
              <th>区间</th>
              <th>状态</th>
              <th>净盈亏</th>
              <th>净收益</th>
              <th>最大回撤</th>
              <th>已平交易</th>
              <th>创建时间（ET）</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr>
                <td colSpan={10} className="muted">
                  暂无历史回测记录。
                </td>
              </tr>
            ) : (
              items.map((item) => {
                const isCurrent = item.id === currentJobId;
                const isReference = item.id === referenceId;
                const decision =
                  item.status === "succeeded" && currentSide.compareKey
                    ? overlayCompatibility(currentSide, {
                        compareKey: item.compare_key ?? "",
                        benchmarkKey: item.benchmark_key ?? "",
                        dates: item.dates ?? [],
                      })
                    : {
                        overlay: false,
                        deltaOverlay: false,
                        reason:
                          item.status !== "succeeded"
                            ? "仅已完成的任务可叠加。"
                            : "请先打开一个已完成的回测结果。",
                      };
                const isRunning =
                  item.status === "queued" || item.status === "running";

                return (
                  <tr
                    key={item.id}
                    className={isCurrent ? "selected" : undefined}
                  >
                    <td>
                      <span className="run-name">
                        {item.label || item.strategy}
                      </span>
                      {item.label && item.strategy ? (
                        <small className="muted"> · {item.strategy}</small>
                      ) : null}
                    </td>
                    <td>
                      {item.symbol} · {item.period}
                    </td>
                    <td className="num">
                      {item.start_date} ~ {item.end_date}
                    </td>
                    <td>{statusLabels[item.status] ?? item.status}</td>
                    <td
                      className={`num ${item.summary ? tone(item.summary.netPnl) : ""}`}
                    >
                      {item.summary ? signedMoney(item.summary.netPnl) : "—"}
                    </td>
                    <td className="num">
                      {item.summary ? percent(item.summary.netReturn) : "—"}
                    </td>
                    <td className="num">
                      {item.summary ? drawdownPercent(item.summary.pctB) : "—"}
                    </td>
                    <td className="num">
                      {item.summary ? item.summary.closed : "—"}
                    </td>
                    <td className="num">{formatDateTimeEt(item.created_at)}</td>
                    <td>
                      <div className="row-actions">
                        <button
                          type="button"
                          className="btn-small"
                          onClick={() => onOpen(item.id)}
                        >
                          打开
                        </button>
                        {isReference ? (
                          <button
                            type="button"
                            className="btn-small"
                            onClick={() => onToggleReference(null)}
                          >
                            取消叠加
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn-small"
                            disabled={!decision.overlay || isCurrent}
                            title={decision.reason ?? "可以叠加"}
                            onClick={() => onToggleReference(item.id)}
                          >
                            叠加
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn-small"
                          onClick={() => onUseTemplate(item)}
                        >
                          以此为模板
                        </button>
                        <button
                          type="button"
                          className="btn-small"
                          onClick={() => onRerun(item.id)}
                        >
                          复跑
                        </button>
                        {isRunning ? (
                          <button
                            type="button"
                            className="btn-small"
                            onClick={() => onCancel(item.id)}
                          >
                            取消
                          </button>
                        ) : confirmDeleteId === item.id ? (
                          <>
                            <button
                              type="button"
                              className="btn-small btn-danger"
                              onClick={() => {
                                setConfirmDeleteId(null);
                                onDelete(item.id);
                              }}
                            >
                              确认删除
                            </button>
                            <button
                              type="button"
                              className="btn-small"
                              onClick={() => setConfirmDeleteId(null)}
                            >
                              取消
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="btn-small"
                            onClick={() => setConfirmDeleteId(item.id)}
                          >
                            删除
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {hasMore ? (
        <div className="toolbar pagination-bar">
          <button type="button" disabled={loadingMore} onClick={onLoadMore}>
            {loadingMore ? "加载中…" : "加载更多"}
          </button>
        </div>
      ) : null}
    </section>
  );
}
