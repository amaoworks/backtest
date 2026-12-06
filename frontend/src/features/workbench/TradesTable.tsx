import { useMemo, useState } from "react";
import { money, price2, shares, signedMoney, tone } from "../../lib/time";
import type { ChartFill } from "./types";

export function TradesTable({
  fills,
  selectedOrder,
  onSelectTrade,
}: {
  fills: ChartFill[];
  selectedOrder: number | null;
  onSelectTrade: (date: string, orderId: number) => void;
}) {
  const [sideFilter, setSideFilter] = useState<"ALL" | "BUY" | "SELL">("ALL");

  const buyCount = useMemo(
    () => fills.filter((item) => item.side === "BUY").length,
    [fills],
  );
  const sellCount = fills.length - buyCount;

  const visible = useMemo(() => {
    if (sideFilter === "ALL") return fills;
    return fills.filter((item) => item.side === sideFilter);
  }, [fills, sideFilter]);

  return (
    <div className="trades-pane">
      <div className="pane-bar">
        <div className="seg-group" role="group" aria-label="成交方向筛选">
          <button
            type="button"
            className="seg-btn"
            aria-pressed={sideFilter === "ALL"}
            onClick={() => setSideFilter("ALL")}
          >
            全部 ({fills.length})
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
                <td colSpan={8} className="muted">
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
