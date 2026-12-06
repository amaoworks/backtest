import { useMemo, useState } from "react";
import { overlayCompatibility, type CompareSide } from "../../lib/compare";
import { strategyDisplayName, type StrategySchema } from "../../lib/form";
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
  strategies,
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
  strategies: StrategySchema[];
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
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<
    "all" | "succeeded" | "failed"
  >("all");
  const referenceJob = items.find((item) => item.id === referenceId);

  const visibleItems = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return items.filter((item) => {
      if (statusFilter !== "all" && item.status !== statusFilter) return false;
      if (!needle) return true;
      const hay = [
        item.label ?? "",
        item.symbol ?? "",
        item.strategy ?? "",
        strategyDisplayName(strategies, item.strategy),
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(needle);
    });
  }, [items, query, statusFilter, strategies]);

  return (
    <section className="history-pane" aria-labelledby="history-title">
      <div className="pane-bar history-head">
        <div>
          <h2 id="history-title">实验对比与历史</h2>
          <p className="subline">
            相同行情版本、区间与初始资金的结果可叠加对比；所有时间均为美东时间（ET）。
          </p>
        </div>
        {items.length > 0 ? (
          <div className="history-filters">
            <input
              aria-label="筛选历史回测"
              className="history-search"
              placeholder="筛选标签 / 标的 / 策略"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <div className="toolbar" role="group" aria-label="历史状态筛选">
              <button
                type="button"
                className="btn-small"
                aria-pressed={statusFilter === "all"}
                onClick={() => setStatusFilter("all")}
              >
                全部
              </button>
              <button
                type="button"
                className="btn-small"
                aria-pressed={statusFilter === "succeeded"}
                onClick={() => setStatusFilter("succeeded")}
              >
                已完成
              </button>
              <button
                type="button"
                className="btn-small"
                aria-pressed={statusFilter === "failed"}
                onClick={() => setStatusFilter("failed")}
              >
                失败
              </button>
            </div>
          </div>
        ) : null}
      </div>

      {referenceJob?.summary && currentNetPnl !== null ? (
        <div className="comparison" data-testid="compare-summary">
          #当前{" "}
          <strong className={`num ${tone(currentNetPnl)}`}>
            {signedMoney(currentNetPnl)}
          </strong>{" "}
          · #参考（
          {referenceJob.label ||
            strategyDisplayName(strategies, referenceJob.strategy)}
          ）{" "}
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
            {visibleItems.length === 0 ? (
              <tr>
                <td colSpan={10} className="muted">
                  {items.length === 0
                    ? "暂无历史回测记录。"
                    : "没有匹配筛选条件的历史记录。"}
                </td>
              </tr>
            ) : (
              visibleItems.map((item) => {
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
                const stratName = strategyDisplayName(
                  strategies,
                  item.strategy,
                );

                return (
                  <tr
                    key={item.id}
                    className={isCurrent ? "selected" : undefined}
                  >
                    <td>
                      <span className="run-name">
                        {item.label || stratName}
                      </span>
                      {item.label && item.strategy ? (
                        <small className="muted"> · {stratName}</small>
                      ) : null}
                    </td>
                    <td>
                      {item.symbol} · {item.period}
                    </td>
                    <td className="num">
                      {item.start_date} ~ {item.end_date}
                    </td>
                    <td>
                      <span className={`status-pill status-${item.status}`}>
                        {statusLabels[item.status] ?? item.status}
                      </span>
                    </td>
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
