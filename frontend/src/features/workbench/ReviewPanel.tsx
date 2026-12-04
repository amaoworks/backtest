import { useEffect, useMemo, useState } from "react";
import { playbackFrame } from "../../lib/playback";
import { money, price2, shares, signedMoney, tone } from "../../lib/time";
import { ReviewChart } from "./charts";
import type {
  Bar,
  DayPayload,
  OverviewDay,
  SummaryDocument,
  TradeEvent,
} from "./types";

function eventKindLabel(kind: TradeEvent["kind"]): string {
  if (kind === "fill") return "成交 (fill)";
  if (kind === "cancel") return "撤单 (cancel)";
  return "委托 (submit)";
}

function FillDetail({
  events,
  bars,
  selected,
}: {
  events: TradeEvent[];
  bars: Bar[];
  selected: number | null;
}) {
  const event =
    events.find((item) => item.orderId === selected && item.kind === "fill") ??
    events.find((item) => item.orderId === selected);
  if (!event) {
    return (
      <div className="inspector" data-testid="fill-detail">
        <p className="muted">点击左侧订单事件查看成交与当根行情详情。</p>
      </div>
    );
  }
  const bar = bars[event.barIndex];
  const title = `${event.kind === "fill" ? "成交" : event.kind === "cancel" ? "撤单" : "委托"} · ${event.side === "BUY" ? "买入" : "卖出"} · #${event.orderId}`;
  return (
    <div className="inspector" data-testid="fill-detail">
      <h3>{title}</h3>
      <p className="reason">{event.reason}</p>
      <dl className="detail">
        <dt>价格</dt>
        <dd className="num">{price2(event.price)}</dd>
        <dt>数量</dt>
        <dd className="num">{shares(event.quantity)} 股</dd>
        <dt>费用</dt>
        <dd className="num">
          {event.fee !== undefined ? money(event.fee) : "—"}
        </dd>
        <dt>平仓盈亏</dt>
        <dd
          className={`num ${event.realizedPnl !== undefined ? tone(event.realizedPnl) : ""}`}
        >
          {event.realizedPnl !== undefined
            ? signedMoney(event.realizedPnl)
            : "—"}
        </dd>
        <dt>行情时间（ET）</dt>
        <dd className="num">{event.ts}</dd>
        <dt>收盘价</dt>
        <dd className="num">{bar ? price2(bar.close) : "—"}</dd>
        <dt>策略持股</dt>
        <dd className="num">{bar ? `${shares(bar.position)} 股` : "—"}</dd>
        <dt>高低区间</dt>
        <dd className="num">
          {bar ? `${price2(bar.low)} – ${price2(bar.high)}` : "—"}
        </dd>
      </dl>
    </div>
  );
}

export function ReviewPanel({
  jobId,
  dayData,
  dayOverview,
  summaryDoc,
  selected,
  onSelectOrder,
  onStatusMessage,
}: {
  jobId: string | null;
  dayData: DayPayload | undefined;
  dayOverview: OverviewDay | undefined;
  summaryDoc: SummaryDocument | undefined;
  selected: number | null;
  onSelectOrder: (orderId: number | null) => void;
  onStatusMessage: (text: string) => void;
}) {
  const scopeKey = `${jobId ?? ""}|${dayData?.date ?? ""}`;
  const [playback, setPlayback] = useState<{
    scope: string;
    cursor: number | null;
    playing: boolean;
  }>({ scope: scopeKey, cursor: null, playing: false });
  const [speed, setSpeed] = useState<1 | 2 | 4>(1);
  const [filter, setFilter] = useState<"all" | "fill" | "cancel">("all");

  const cursor = playback.scope === scopeKey ? playback.cursor : null;
  const playing = playback.scope === scopeKey ? playback.playing : false;

  function updatePlayback(
    updater: (prev: { cursor: number | null; playing: boolean }) => {
      cursor: number | null;
      playing: boolean;
    },
  ) {
    setPlayback((current) => {
      const base =
        current.scope === scopeKey
          ? { cursor: current.cursor, playing: current.playing }
          : { cursor: null, playing: false };
      return { scope: scopeKey, ...updater(base) };
    });
  }

  useEffect(() => {
    if (!playing || !dayData || dayData.bars.length < 2) return;
    const intervalMs = Math.max(30, Math.round(155 / speed));
    const timer = window.setInterval(() => {
      setPlayback((current) => {
        if (current.scope !== scopeKey || !current.playing) return current;
        const next = (current.cursor ?? 0) + 1;
        if (next >= dayData.bars.length) {
          return { scope: scopeKey, cursor: current.cursor, playing: false };
        }
        return { scope: scopeKey, cursor: next, playing: true };
      });
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [dayData, playing, scopeKey, speed]);

  const frame = useMemo(() => {
    const bars = dayData?.bars ?? [];
    const events = dayData?.events ?? [];
    return playbackFrame(bars, events, cursor);
  }, [cursor, dayData]);

  const filteredEvents = useMemo(() => {
    const all = dayData?.events ?? [];
    if (filter === "all") return all;
    return all.filter((event) => event.kind === filter);
  }, [dayData, filter]);

  const barsCount = dayData?.bars.length ?? 0;
  const cursorBar =
    dayData && barsCount > 0
      ? dayData.bars[cursor ?? barsCount - 1]
      : undefined;

  async function handleExportJson() {
    if (!jobId) return;
    try {
      const response = await fetch(`/api/jobs/${jobId}/export/result.json`);
      if (!response.ok) {
        onStatusMessage("导出结果 JSON 失败");
        return;
      }
      const rawText = await response.text();
      const exported = JSON.parse(rawText) as SummaryDocument;
      const blob = new Blob([rawText], {
        type: "application/json;charset=utf-8",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `backtest-${jobId}-result.json`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);

      const same =
        JSON.stringify(exported.summary) ===
        JSON.stringify(summaryDoc?.summary);
      onStatusMessage(
        same ? "页面指标与导出结果一致" : "页面指标与导出结果不一致",
      );
    } catch {
      onStatusMessage("导出结果 JSON 失败");
    }
  }

  return (
    <section className="panel" aria-labelledby="review-title">
      <div className="panel-head">
        <div>
          <h2 id="review-title">交易复盘</h2>
          <p className="subline">
            {dayData
              ? `${dayData.date}（${dayData.granularity === "intraday" ? "5 分钟 · 当日全部 K 线" : "日线 · 前后各 15 根窗口"} · 美东时间 ET）`
              : "选择交易日后查看 K 线与订单事件。"}
          </p>
        </div>
        {dayOverview ? (
          <div className="day-meta">
            <span>
              当日净盈亏{" "}
              <b className={`num ${tone(dayOverview.dailyPnl)}`}>
                {signedMoney(dayOverview.dailyPnl)}
              </b>
            </span>
            {dayOverview.dailyDelta !== undefined ? (
              <span>
                当日相对基准变化{" "}
                <b className={`num ${tone(dayOverview.dailyDelta)}`}>
                  {signedMoney(dayOverview.dailyDelta)}
                </b>
              </span>
            ) : null}
            <span>
              成交次数 <b className="num">{dayOverview.fills}</b>
            </span>
          </div>
        ) : null}
      </div>

      <div className="legend">
        <span>
          <i className="line" /> 策略持股（副图阶梯线）
        </span>
        <span className="up">▲ 买入成交</span>
        <span className="down">▼ 卖出成交</span>
        <span className="gold">◆ 当前选中订单</span>
      </div>

      {dayData ? (
        <ReviewChart
          date={dayData.date}
          bars={frame.bars}
          events={frame.events}
          selected={selected}
          onClickChart={() => {
            if (cursor !== null) {
              updatePlayback(() => ({ cursor: null, playing: false }));
            }
          }}
        />
      ) : (
        <p className="muted">选择交易日后查看 K 线。</p>
      )}

      {barsCount >= 2 ? (
        <div className="replay">
          <button
            type="button"
            onClick={() => {
              updatePlayback((prev) => {
                const startOver =
                  !prev.playing &&
                  (prev.cursor === null || prev.cursor >= barsCount - 1);
                return {
                  cursor: startOver ? 0 : prev.cursor,
                  playing: !prev.playing,
                };
              });
            }}
          >
            {playing ? "暂停" : "播放"}
          </button>
          <select
            aria-label="播放速度"
            value={speed}
            onChange={(event) =>
              setSpeed(Number(event.target.value) as 1 | 2 | 4)
            }
          >
            <option value={1}>1×</option>
            <option value={2}>2×</option>
            <option value={4}>4×</option>
          </select>
          <input
            aria-label="回放"
            type="range"
            min={0}
            max={Math.max(barsCount - 1, 0)}
            value={cursor ?? barsCount - 1}
            onChange={(event) => {
              const nextCursor = Number(event.target.value);
              updatePlayback(() => ({ cursor: nextCursor, playing: false }));
            }}
          />
          <output className="num replay-clock">
            {cursorBar
              ? `${cursorBar.date ?? dayData?.date ?? ""} ${cursorBar.time} ET`
              : ""}
          </output>
          {cursor !== null ? (
            <button
              type="button"
              className="btn-small"
              onClick={() => {
                updatePlayback(() => ({ cursor: null, playing: false }));
              }}
            >
              退出回放
            </button>
          ) : null}
        </div>
      ) : null}

      <div className="toolbar filters" role="group" aria-label="订单事件筛选">
        <button
          type="button"
          aria-pressed={filter === "all"}
          onClick={() => setFilter("all")}
        >
          全部 ({dayData?.events.length ?? 0})
        </button>
        <button
          type="button"
          aria-pressed={filter === "fill"}
          onClick={() => setFilter("fill")}
        >
          成交 (
          {(dayData?.events ?? []).filter((e) => e.kind === "fill").length})
        </button>
        <button
          type="button"
          aria-pressed={filter === "cancel"}
          onClick={() => setFilter("cancel")}
        >
          撤单 (
          {(dayData?.events ?? []).filter((e) => e.kind === "cancel").length})
        </button>
      </div>

      <div className="event-grid">
        <div className="scroll" tabIndex={0} aria-label="订单事件表">
          <table>
            <thead>
              <tr>
                <th>时间（ET）</th>
                <th>事件</th>
                <th>方向</th>
                <th>价格</th>
                <th>股数</th>
              </tr>
            </thead>
            <tbody>
              {filteredEvents.length === 0 ? (
                <tr>
                  <td colSpan={5} className="muted">
                    当日无匹配订单事件。
                  </td>
                </tr>
              ) : (
                filteredEvents.map((event) => {
                  const hidden = cursor !== null && event.barIndex > cursor;
                  return (
                    <tr
                      key={`${event.orderId}-${event.kind}-${event.barIndex}`}
                      className={`${hidden ? "future" : ""} ${selected === event.orderId ? "selected" : ""}`}
                      data-future={hidden ? "true" : "false"}
                      onClick={() => {
                        onSelectOrder(event.orderId);
                        updatePlayback(() => ({
                          cursor: null,
                          playing: false,
                        }));
                      }}
                    >
                      <td className="num">{event.ts.slice(11, 16)}</td>
                      <td>{eventKindLabel(event.kind)}</td>
                      <td className={event.side === "BUY" ? "up" : "down"}>
                        {event.side}
                      </td>
                      <td className="num">{price2(event.price)}</td>
                      <td className="num">{shares(event.quantity)}</td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
        <FillDetail
          events={dayData?.events ?? []}
          bars={dayData?.bars ?? []}
          selected={selected}
        />
      </div>

      <div className="toolbar export-bar">
        <button
          type="button"
          disabled={!jobId || !summaryDoc}
          onClick={() => void handleExportJson()}
        >
          导出结果 JSON
        </button>
        {jobId && summaryDoc ? (
          <a
            className="btn-link"
            href={`/api/jobs/${jobId}/export/trades.csv`}
            download={`backtest-${jobId}-trades.csv`}
          >
            导出成交 CSV
          </a>
        ) : (
          <span className="btn-link disabled">导出成交 CSV</span>
        )}
      </div>
    </section>
  );
}
