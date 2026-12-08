import { useEffect, useMemo, useState } from "react";
import { playbackFrame } from "../../lib/playback";
import {
  money,
  positionLabel,
  price2,
  shares,
  signedMoney,
  tone,
} from "../../lib/time";
import { ReviewChart } from "./charts";
import { TradeScopeControl } from "./TradeScopeControl";
import type {
  Bar,
  DayPayload,
  OverviewDay,
  TradeEvent,
  TradeScope,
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
  const legLabel = event.legName ?? event.legId;
  const title = `${event.kind === "fill" ? "成交" : event.kind === "cancel" ? "撤单" : "委托"} · ${event.side === "BUY" ? "买入" : "卖出"} · #${event.orderId}`;
  return (
    <div className="inspector" data-testid="fill-detail">
      <h3>{title}</h3>
      <p className="reason">{event.reason}</p>
      <dl className="detail">
        {legLabel && (
          <>
            <dt>策略腿</dt>
            <dd>{legLabel}</dd>
          </>
        )}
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
        <dt>组合持仓</dt>
        <dd className="num">{bar ? positionLabel(bar.position) : "—"}</dd>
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
  overviewDays,
  activeDay,
  activeDayIndex,
  selected,
  canJumpWorst,
  canJumpLastFill,
  onSelectDay,
  onJumpWorstDay,
  onJumpLastFill,
  onSelectOrder,
  scope,
  onScopeChange,
}: {
  jobId: string | null;
  dayData: DayPayload | undefined;
  dayOverview: OverviewDay | undefined;
  overviewDays: OverviewDay[];
  activeDay: string | null;
  activeDayIndex: number;
  selected: number | null;
  canJumpWorst: boolean;
  canJumpLastFill: boolean;
  onSelectDay: (date: string) => void;
  onJumpWorstDay: () => void;
  onJumpLastFill: () => void;
  onSelectOrder: (orderId: number | null) => void;
  scope: TradeScope;
  onScopeChange: (scope: TradeScope) => void;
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

  const hasLegEvents = dayData?.legEvents !== undefined;
  const activeScope = hasLegEvents ? scope : "portfolio";
  const events = activeScope === "legs" ? dayData?.legEvents : dayData?.events;
  const showLegLabels =
    hasLegEvents || events?.some((event) => event.legId || event.legName);
  const frame = useMemo(
    () => playbackFrame(dayData?.bars ?? [], events ?? [], cursor),
    [cursor, dayData, events],
  );

  const filteredEvents = useMemo(() => {
    const current = events ?? [];
    return filter === "all"
      ? current
      : current.filter((event) => event.kind === filter);
  }, [events, filter]);

  const barsCount = dayData?.bars.length ?? 0;
  const cursorBar =
    dayData && barsCount > 0
      ? dayData.bars[cursor ?? barsCount - 1]
      : undefined;

  return (
    <div className="review-pane" aria-label="逐日交易复盘">
      <div className="pane-bar review-bar">
        <div className="toolbar">
          <button
            type="button"
            className="btn-small"
            aria-label="前一日"
            title="上一交易日"
            disabled={activeDayIndex <= 0}
            onClick={() => {
              if (activeDayIndex > 0) {
                onSelectDay(overviewDays[activeDayIndex - 1].date);
              }
            }}
          >
            ◀
          </button>
          <label className="inline-label">
            交易日
            <select
              aria-label="交易日"
              value={activeDay ?? ""}
              onChange={(event) => onSelectDay(event.target.value)}
            >
              {overviewDays.map((item) => (
                <option key={item.date} value={item.date}>
                  {item.date}
                  {item.fills > 0 ? ` (${item.fills}笔)` : ""}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn-small"
            aria-label="后一日"
            title="下一交易日"
            disabled={
              activeDayIndex < 0 || activeDayIndex >= overviewDays.length - 1
            }
            onClick={() => {
              if (
                activeDayIndex >= 0 &&
                activeDayIndex < overviewDays.length - 1
              ) {
                onSelectDay(overviewDays[activeDayIndex + 1].date);
              }
            }}
          >
            ▶
          </button>
          <button
            type="button"
            className="btn-small"
            disabled={!canJumpWorst}
            onClick={onJumpWorstDay}
          >
            查看策略最亏日
          </button>
          <button
            type="button"
            className="btn-small"
            disabled={!canJumpLastFill}
            onClick={onJumpLastFill}
          >
            最近一次成交
          </button>
        </div>

        {dayOverview ? (
          <div className="day-meta">
            <span>
              当日盈亏{" "}
              <b className={`num ${tone(dayOverview.dailyPnl)}`}>
                {signedMoney(dayOverview.dailyPnl)}
              </b>
            </span>
            {dayOverview.dailyDelta !== undefined ? (
              <span>
                相对基准{" "}
                <b className={`num ${tone(dayOverview.dailyDelta)}`}>
                  {signedMoney(dayOverview.dailyDelta)}
                </b>
              </span>
            ) : null}
            <span>
              成交 <b className="num">{dayOverview.fills}</b>
            </span>
          </div>
        ) : null}
      </div>

      <div className="review-chart-block">
        <div className="review-subbar">
          <span className="subline">
            {dayData
              ? `${dayData.date}（${dayData.granularity === "intraday" ? "5 分钟 · 当日全部 K 线" : "日线 · 前后各 15 根窗口"} · 美东时间 ET）`
              : "选择交易日后查看 K 线与订单事件。"}
          </span>
          <div className="legend">
            <span>
              <i className="line blue" /> 持仓阶梯
            </span>
            <span className="up">▲ 买入</span>
            <span className="down">▼ 卖出</span>
            <span className="gold">◆ 选中订单</span>
          </div>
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
          <div className="empty-inline">
            <p className="muted">选择交易日后查看 K 线。</p>
          </div>
        )}

        {barsCount >= 2 ? (
          <div className="replay">
            <button
              type="button"
              className="btn-small"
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
      </div>

      <div className="pane-bar">
        {hasLegEvents && (
          <TradeScopeControl
            scope={activeScope}
            onChange={onScopeChange}
            label="复盘事件来源"
            labels={{ portfolio: "组合事件", legs: "分腿事件" }}
          />
        )}
        <div className="seg-group" role="group" aria-label="订单事件筛选">
          <button
            type="button"
            className="seg-btn"
            aria-pressed={filter === "all"}
            onClick={() => setFilter("all")}
          >
            全部 ({events?.length ?? 0})
          </button>
          <button
            type="button"
            className="seg-btn"
            aria-pressed={filter === "fill"}
            onClick={() => setFilter("fill")}
          >
            成交 ({(events ?? []).filter((e) => e.kind === "fill").length})
          </button>
          <button
            type="button"
            className="seg-btn"
            aria-pressed={filter === "cancel"}
            onClick={() => setFilter("cancel")}
          >
            撤单 ({(events ?? []).filter((e) => e.kind === "cancel").length})
          </button>
        </div>
      </div>

      <div className="event-grid">
        <div className="scroll" tabIndex={0} aria-label="订单事件表">
          <table>
            <thead>
              <tr>
                <th>时间（ET）</th>
                <th>事件</th>
                <th>方向</th>
                {showLegLabels && <th>策略腿</th>}
                <th>价格</th>
                <th>股数</th>
              </tr>
            </thead>
            <tbody>
              {filteredEvents.length === 0 ? (
                <tr>
                  <td colSpan={showLegLabels ? 6 : 5} className="muted">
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
                      {showLegLabels && (
                        <td>{event.legName ?? event.legId ?? "—"}</td>
                      )}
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
          events={events ?? []}
          bars={dayData?.bars ?? []}
          selected={selected}
        />
      </div>
    </div>
  );
}
