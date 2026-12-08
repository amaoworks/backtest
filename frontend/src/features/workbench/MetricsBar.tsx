import {
  drawdownPercent,
  money,
  percent,
  positionLabel,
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

  if (!metrics) return null;

  return (
    <section className="kpi-wrap" aria-label="回测指标">
      <div className="kpi-ribbon">
        <div className="kpi-cell">
          <span className="kpi-label">策略净盈亏</span>
          <strong
            className={`kpi-value num ${tone(metrics.netPnl)}`}
            data-testid="net-pnl"
          >
            {signedMoney(metrics.netPnl)}
          </strong>
          <span className={`kpi-sub num ${tone(metrics.netReturn)}`}>
            收益率 {percent(metrics.netReturn)}
          </span>
        </div>

        <div className="kpi-cell">
          <span className="kpi-label">相对基准 (Alpha)</span>
          <strong className={`kpi-value num ${tone(metrics.delta)}`}>
            {signedMoney(metrics.delta)}
          </strong>
          <span className="kpi-sub num">
            基准 {signedMoney(metrics.benchmarkPnl)}
          </span>
        </div>

        <div className="kpi-cell">
          <span className="kpi-label">策略最大回撤</span>
          <strong className="kpi-value num down">
            {drawdownPercent(metrics.pctB)}
          </strong>
          <span className="kpi-sub num">
            {money(metrics.ddB)} / 基准 {money(metrics.ddA)}
          </span>
        </div>

        <div className="kpi-cell">
          <span className="kpi-label">已平交易 / 胜率</span>
          <strong className="kpi-value num">
            {metrics.closed} / {percent(metrics.winRate)}
          </strong>
          <span className="kpi-sub num">
            盈利 {metrics.wins} 笔 · 峰值 {shares(metrics.maxPosition)} 股
          </span>
        </div>

        <div className="kpi-cell">
          <span className="kpi-label">期末持仓</span>
          <strong className="kpi-value num" data-testid="open-position">
            {positionLabel(metrics.openPosition.quantity)}
          </strong>
          <span className="kpi-sub num">
            {metrics.openPosition.quantity !== 0
              ? `${metrics.openPosition.unrealizedPnl < 0 ? "浮亏" : "浮盈"} ${signedMoney(metrics.openPosition.unrealizedPnl)}`
              : `总费用 ${money(metrics.totalFees)}`}
          </span>
        </div>
      </div>

      {metrics.legs?.length ? (
        <div className="leg-attribution scroll" tabIndex={0}>
          <table>
            <caption>分腿收益归因</caption>
            <thead>
              <tr>
                {[
                  "策略腿",
                  "角色",
                  "多空",
                  "净盈亏",
                  "已实现",
                  "未实现",
                  "总费用",
                  "成交数",
                  "已平 / 胜率",
                  "期末持仓",
                ].map((label) => (
                  <th key={label} scope="col">
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {metrics.legs.map((leg) => (
                <tr key={leg.id}>
                  <th scope="row" title={leg.id}>
                    {leg.name}
                  </th>
                  <td>{leg.role === "base" ? "底仓" : "叠加增强"}</td>
                  <td>{leg.direction === "short" ? "做空" : "做多"}</td>
                  {[leg.netPnl, leg.realizedPnl, leg.unrealizedPnl].map(
                    (pnl, index) => (
                      <td className={`num ${tone(pnl)}`} key={index}>
                        {signedMoney(pnl)}
                      </td>
                    ),
                  )}
                  <td className="num">{money(leg.totalFees)}</td>
                  <td className="num">{leg.fills}</td>
                  <td className="num">
                    {leg.closed} /{" "}
                    {percent(leg.closed ? leg.wins / leg.closed : null)}
                  </td>
                  <td className="num">
                    {positionLabel(leg.openPosition.quantity)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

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
        {engineMeta?.name ? (
          <span>
            引擎 <b className="num">{engineMeta.name}</b>
          </span>
        ) : null}
        {summaryDoc?.source ? (
          <span>
            {summaryDoc.source} · 美东常规时段（RTH）
            {dataMeta?.adjustment === "qfq" ? " · 前复权近似总收益" : ""}
          </span>
        ) : null}
      </div>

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
