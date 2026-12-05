import {
  drawdownPercent,
  money,
  percent,
  shares,
  signedMoney,
  tone,
} from "../../lib/time";
import type { SummaryDocument } from "./types";

export function MetricsBar({
  summaryDoc,
}: {
  summaryDoc: SummaryDocument | undefined;
}) {
  const metrics = summaryDoc?.summary;
  const warnings = summaryDoc?.meta?.warnings ?? [];
  const dataMeta = summaryDoc?.meta?.data;
  const engineMeta = summaryDoc?.meta?.engine;

  return (
    <section className="metrics-wrap" aria-label="回测指标">
      <div className="metrics">
        <article className="metric metric-primary">
          <span className="muted">策略净盈亏</span>
          <strong
            className={`num ${metrics ? tone(metrics.netPnl) : ""}`}
            data-testid="net-pnl"
          >
            {metrics ? signedMoney(metrics.netPnl) : "—"}
          </strong>
          <small>
            {metrics ? `净收益率 ${percent(metrics.netReturn)}` : "—"}
          </small>
        </article>
        <article className="metric">
          <span className="muted">相对基准</span>
          <strong className={`num ${metrics ? tone(metrics.delta) : ""}`}>
            {metrics ? signedMoney(metrics.delta) : "—"}
          </strong>
          <small>
            {metrics
              ? `策略减基准 · 基准 ${signedMoney(metrics.benchmarkPnl)}`
              : "—"}
          </small>
        </article>
        <article className="metric">
          <span className="muted">策略最大回撤 %</span>
          <strong className="num">
            {metrics ? drawdownPercent(metrics.pctB) : "—"}
          </strong>
          <small>
            {metrics
              ? `策略 ${money(metrics.ddB)} · 基准 ${money(metrics.ddA)}`
              : "—"}
          </small>
        </article>
        <article className="metric">
          <span className="muted">已平交易 / 胜率</span>
          <strong className="num">
            {metrics ? `${metrics.closed} / ${percent(metrics.winRate)}` : "—"}
          </strong>
          <small>
            {metrics
              ? `盈利 ${metrics.wins} 笔 · 峰值持股 ${shares(metrics.maxPosition)} 股`
              : "峰值持股 —"}
          </small>
        </article>
      </div>

      {metrics ? (
        <div className="meta-strip" data-testid="metrics-meta">
          {metrics.realizedPnl !== undefined ? (
            <span>
              已实现盈亏{" "}
              <b className={`num ${tone(metrics.realizedPnl)}`}>
                {signedMoney(metrics.realizedPnl)}
              </b>
            </span>
          ) : null}
          <span>
            总费用 <b className="num">{money(metrics.totalFees)}</b>
          </span>
          <span>
            期末未平仓{" "}
            <b className="num">
              {metrics.openPosition.quantity > 0
                ? `${shares(metrics.openPosition.quantity)} 股（浮盈 ${signedMoney(metrics.openPosition.unrealizedPnl)}）`
                : "空仓（0 股）"}
            </b>
          </span>
          {engineMeta?.name ? (
            <span>
              引擎 <b className="num">{engineMeta.name}</b>
            </span>
          ) : null}
          {summaryDoc?.source ? (
            <span>
              数据口径：{summaryDoc.source} · 美东常规时段（RTH）
              {dataMeta?.adjustment === "qfq"
                ? " · 不单计股息，前复权近似总收益"
                : ""}
            </span>
          ) : null}
        </div>
      ) : null}

      {warnings.length > 0 ? (
        <ul className="warnings" aria-label="回测提示">
          {warnings.map((warning, index) => (
            <li key={`${index}-${warning}`}>{warning}</li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
