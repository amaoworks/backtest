import { useState } from "react";
import { money, price2, shares, signedMoney, tone } from "../../lib/time";
import { TradeScopeControl } from "./TradeScopeControl";
import type { ChartFill, TradeScope } from "./types";

type SideFilter = "ALL" | "BUY" | "SELL";

export function filterTradeFills(
  fills: ChartFill[],
  side: SideFilter,
  leg: string,
): ChartFill[] {
  return fills.filter(
    (fill) =>
      (side === "ALL" || fill.side === side) &&
      (!leg || (fill.legId ?? fill.legName) === leg),
  );
}

export function TradesTable({
  fills,
  legFills,
  scope,
  onScopeChange,
  selectedOrder,
  onSelectTrade,
}: {
  fills: ChartFill[];
  legFills?: ChartFill[];
  scope: TradeScope;
  onScopeChange: (scope: TradeScope) => void;
  selectedOrder: number | null;
  onSelectTrade: (date: string, orderId: number) => void;
}) {
  const [sideFilter, setSideFilter] = useState<SideFilter>("ALL");
  const [legFilter, setLegFilter] = useState("");
  const hasLegFills = legFills !== undefined;
  const activeScope = hasLegFills ? scope : "portfolio";
  const source = activeScope === "legs" ? (legFills ?? []) : fills;
  const legs = new Map<string, string>();
  for (const item of source) {
    const id = item.legId ?? item.legName;
    if (id) legs.set(id, item.legName ?? id);
  }
  const showLegs = hasLegFills || legs.size > 0;
  const matchingLeg = filterTradeFills(
    source,
    "ALL",
    legs.has(legFilter) ? legFilter : "",
  );
  const buyCount = filterTradeFills(matchingLeg, "BUY", "").length;
  const sellCount = matchingLeg.length - buyCount;
  const visible = filterTradeFills(matchingLeg, sideFilter, "");

  return (
    <div className="trades-pane">
      <div className="pane-bar">
        {hasLegFills && (
          <TradeScopeControl
            scope={activeScope}
            onChange={onScopeChange}
            label="成交明细来源"
            labels={{ portfolio: "组合实际成交", legs: "分腿成交明细" }}
          />
        )}
        {legs.size > 0 && (
          <label className="trade-leg-filter">
            策略腿
            <select
              aria-label="按策略腿筛选成交"
              value={legs.has(legFilter) ? legFilter : ""}
              onChange={(event) => setLegFilter(event.target.value)}
            >
              <option value="">全部腿</option>
              {[...legs].map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="seg-group" role="group" aria-label="成交方向筛选">
          <button
            type="button"
            className="seg-btn"
            aria-pressed={sideFilter === "ALL"}
            onClick={() => setSideFilter("ALL")}
          >
            全部 ({matchingLeg.length})
          </button>
          <button
            type="button"
            className="seg-btn"
            aria-pressed={sideFilter === "BUY"}
            onClick={() => setSideFilter("BUY")}
          >
            买入 ({buyCount})
          </button>
          <button
            type="button"
            className="seg-btn"
            aria-pressed={sideFilter === "SELL"}
            onClick={() => setSideFilter("SELL")}
          >
            卖出 ({sellCount})
          </button>
        </div>
        <span className="subline">
          点击任意成交行可在主 K 线图上高亮定位买卖点
        </span>
      </div>

      <div
        className="scroll trades-scroll"
        tabIndex={0}
        aria-label="全部成交明细"
      >
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>日期时间（ET）</th>
              <th>方向</th>
              {showLegs && <th>策略腿</th>}
              <th>成交价</th>
              <th>股数</th>
              <th>费用</th>
              <th>平仓盈亏</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            {visible.length === 0 ? (
              <tr>
                <td colSpan={showLegs ? 9 : 8} className="muted">
                  当前回测无匹配成交记录。
                </td>
              </tr>
            ) : (
              visible.map((item) => {
                const isSelected = item.orderId === selectedOrder;
                const isBuy = item.side === "BUY";
                return (
                  <tr
                    key={`${item.orderId}-${item.barIndex}-${item.ts}`}
                    className={isSelected ? "selected" : undefined}
                    onClick={() => onSelectTrade(item.date, item.orderId)}
                  >
                    <td className="num muted">#{item.orderId}</td>
                    <td className="num">
                      {item.date} {item.ts.slice(11, 16)}
                    </td>
                    <td>
                      <span
                        className={`side-tag ${isBuy ? "side-buy" : "side-sell"}`}
                      >
                        {isBuy ? "▲ 买入" : "▼ 卖出"}
                      </span>
                    </td>
                    {showLegs && <td>{item.legName ?? item.legId ?? "—"}</td>}
                    <td className="num">{price2(item.price)}</td>
                    <td className="num">{shares(item.quantity)}</td>
                    <td className="num muted">
                      {item.fee !== undefined ? money(item.fee) : "—"}
                    </td>
                    <td
                      className={`num ${item.realizedPnl !== undefined ? tone(item.realizedPnl) : "muted"}`}
                    >
                      {item.realizedPnl !== undefined
                        ? signedMoney(item.realizedPnl)
                        : "—"}
                    </td>
                    <td className="trade-reason" title={item.reason}>
                      {item.reason}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
