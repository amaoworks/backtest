import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineSeries,
  LineType,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  etWallClockAsUtc,
  positionLabel,
  price2,
  reviewStamp,
  signedMoney,
} from "../../lib/time";
import type { Bar, ChartFill, OverviewDay, TradeEvent } from "./types";

const TV_THEME = {
  bg: "#131722",
  grid: "#1e222d",
  border: "#2a2e39",
  text: "#787b86",
  crosshair: "#787b86",
  crosshairLabel: "#2a2e39",
  bull: "#26a69a",
  bullSoft: "rgba(38, 166, 154, 0.28)",
  bear: "#ef5350",
  bearSoft: "rgba(239, 83, 80, 0.28)",
  benchmark: "#8c9eff",
  accent: "#2962ff",
  amber: "#f7a600",
} as const;

const layout = {
  background: { type: ColorType.Solid, color: TV_THEME.bg },
  textColor: TV_THEME.text,
  fontFamily:
    '"IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  fontSize: 11,
} as const;

function timeToDateString(time: Time | undefined): string | null {
  if (!time) return null;
  if (typeof time === "string") return time;
  if (typeof time === "object" && "year" in time) {
    const month = String(time.month).padStart(2, "0");
    const day = String(time.day).padStart(2, "0");
    return `${time.year}-${month}-${day}`;
  }
  return null;
}

function barChartTime(bar: Bar, resolution: "1d" | "5m" | "1d_agg"): Time {
  if (resolution === "1d" || resolution === "1d_agg") {
    return (bar.date ?? "") as Time;
  }
  return etWallClockAsUtc(reviewStamp(bar.date ?? "", bar)) as UTCTimestamp;
}

function formatVolume(value: number | undefined): string {
  if (value === undefined || !Number.isFinite(value)) return "—";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}K`;
  return String(Math.round(value));
}

export function MainKlineChart({
  symbol,
  resolution,
  bars,
  fills,
  selectedOrder,
  showVolume,
  showPosition,
  showMarkers,
  onSelectBar,
}: {
  symbol: string;
  resolution: "1d" | "5m" | "1d_agg";
  bars: Bar[];
  fills: ChartFill[];
  selectedOrder: number | null;
  showVolume: boolean;
  showPosition: boolean;
  showMarkers: boolean;
  onSelectBar?: (date: string, orderId: number | null) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candlesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const positionRef = useRef<ISeriesApi<"Line"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const onSelectRef = useRef(onSelectBar);
  const barsByTimeRef = useRef<Map<string, { bar: Bar; index: number }>>(
    new Map(),
  );
  const fillsRef = useRef<ChartFill[]>(fills);
  const prevBarsKeyRef = useRef<string>("");

  const [hovered, setHovered] = useState<Bar | null>(null);

  useEffect(() => {
    onSelectRef.current = onSelectBar;
  }, [onSelectBar]);

  useEffect(() => {
    fillsRef.current = fills;
  }, [fills]);

  const timeKey = (time: Time | undefined): string => {
    if (time === undefined) return "";
    if (typeof time === "string") return time;
    if (typeof time === "number") return String(time);
    if (typeof time === "object" && "year" in time) {
      return `${time.year}-${String(time.month).padStart(2, "0")}-${String(time.day).padStart(2, "0")}`;
    }
    return "";
  };

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const chart = createChart(node, {
      height: 440,
      width: node.clientWidth,
      layout,
      rightPriceScale: {
        borderColor: TV_THEME.border,
        scaleMargins: { top: 0.08, bottom: 0.22 },
      },
      timeScale: {
        borderColor: TV_THEME.border,
        timeVisible: true,
        secondsVisible: false,
      },
      grid: {
        vertLines: { color: TV_THEME.grid },
        horzLines: { color: TV_THEME.grid },
      },
      crosshair: {
        vertLine: {
          color: TV_THEME.crosshair,
          width: 1,
          style: 2,
          labelBackgroundColor: TV_THEME.crosshairLabel,
        },
        horzLine: {
          color: TV_THEME.crosshair,
          width: 1,
          style: 2,
          labelBackgroundColor: TV_THEME.crosshairLabel,
        },
      },
    });

    const candles = chart.addSeries(CandlestickSeries, {
      upColor: TV_THEME.bull,
      downColor: TV_THEME.bear,
      borderUpColor: TV_THEME.bull,
      borderDownColor: TV_THEME.bear,
      wickUpColor: TV_THEME.bull,
      wickDownColor: TV_THEME.bear,
    });

    const volume = chart.addSeries(HistogramSeries, {
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });

    const position = chart.addSeries(
      LineSeries,
      {
        color: TV_THEME.benchmark,
        lineWidth: 2,
        lineType: LineType.WithSteps,
        priceFormat: {
          type: "custom",
          formatter: positionLabel,
        },
      },
      1,
    );

    const markers = createSeriesMarkers(candles);

    chart.subscribeCrosshairMove((param) => {
      const key = timeKey(param.time);
      const hit = key ? barsByTimeRef.current.get(key) : undefined;
      setHovered(hit ? hit.bar : null);
    });

    chart.subscribeClick((param) => {
      const key = timeKey(param.time);
      const hit = key ? barsByTimeRef.current.get(key) : undefined;
      if (!hit || !hit.bar.date || !onSelectRef.current) return;
      const barFill =
        fillsRef.current.find((f) => f.barIndex === hit.index) ??
        fillsRef.current.find((f) => f.date === hit.bar.date);
      onSelectRef.current(hit.bar.date, barFill ? barFill.orderId : null);
    });

    chartRef.current = chart;
    candlesRef.current = candles;
    volumeRef.current = volume;
    positionRef.current = position;
    markersRef.current = markers;

    const observer = new ResizeObserver(() => {
      if (node.clientWidth > 0) {
        chart.applyOptions({ width: node.clientWidth });
      }
    });
    observer.observe(node);

    return () => {
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      candlesRef.current = null;
      volumeRef.current = null;
      positionRef.current = null;
      markersRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    const candles = candlesRef.current;
    const volume = volumeRef.current;
    const position = positionRef.current;
    const markers = markersRef.current;
    if (!chart || !candles || !volume || !position || !markers) return;

    chart.timeScale().applyOptions({
      timeVisible: resolution === "5m",
      secondsVisible: false,
    });

    const lookup = new Map<string, { bar: Bar; index: number }>();
    const candleData = bars.map((bar, index) => {
      const time = barChartTime(bar, resolution);
      lookup.set(timeKey(time), { bar, index });
      return {
        time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      };
    });
    barsByTimeRef.current = lookup;

    candles.setData(candleData);

    const hasVolume =
      showVolume && bars.some((bar) => bar.volume !== undefined);
    volume.setData(
      hasVolume
        ? bars.map((bar) => ({
            time: barChartTime(bar, resolution),
            value: bar.volume ?? 0,
            color:
              bar.close >= bar.open ? TV_THEME.bullSoft : TV_THEME.bearSoft,
          }))
        : [],
    );

    position.setData(
      showPosition
        ? bars.map((bar) => ({
            time: barChartTime(bar, resolution),
            value: bar.position,
          }))
        : [],
    );

    const points: SeriesMarker<Time>[] = showMarkers
      ? fills
          .filter((fill) => bars[fill.barIndex] !== undefined)
          .map((fill) => {
            const isSelected = fill.orderId === selectedOrder;
            const isBuy = fill.side === "BUY";
            return {
              time: barChartTime(bars[fill.barIndex], resolution),
              position: isBuy ? "belowBar" : "aboveBar",
              color: isSelected
                ? TV_THEME.amber
                : isBuy
                  ? TV_THEME.bull
                  : TV_THEME.bear,
              shape: isBuy ? "arrowUp" : "arrowDown",
              size: isSelected ? 2 : 1,
              text: isSelected
                ? `${isBuy ? "买" : "卖"} ${fill.quantity}`
                : isBuy
                  ? "B"
                  : "S",
            };
          })
      : [];
    markers.setMarkers(points);

    const barsKey = `${resolution}|${bars.length}|${bars[0]?.date ?? ""}|${bars[bars.length - 1]?.date ?? ""}`;
    const chosenFill =
      selectedOrder !== null
        ? fills.find((fill) => fill.orderId === selectedOrder)
        : undefined;

    if (chosenFill && bars.length > 35 && chosenFill.barIndex < bars.length) {
      const span = resolution === "5m" ? 30 : 20;
      chart.timeScale().setVisibleLogicalRange({
        from: Math.max(0, chosenFill.barIndex - span),
        to: Math.min(bars.length - 1, chosenFill.barIndex + span),
      });
    } else if (prevBarsKeyRef.current !== barsKey && bars.length > 0) {
      chart.timeScale().fitContent();
    }
    prevBarsKeyRef.current = barsKey;
  }, [
    bars,
    fills,
    resolution,
    selectedOrder,
    showMarkers,
    showPosition,
    showVolume,
  ]);

  const activeBar = hovered ?? (bars.length > 0 ? bars[bars.length - 1] : null);
  const barChange = useMemo(() => {
    if (!activeBar || activeBar.open === 0) return null;
    const diff = activeBar.close - activeBar.open;
    const pct = (diff / activeBar.open) * 100;
    return { diff, pct };
  }, [activeBar]);

  const barTone =
    activeBar && activeBar.close >= activeBar.open ? "up" : "down";

  return (
    <div className="kline-wrap">
      {activeBar ? (
        <div className="ohlc-overlay" aria-live="off">
          <span className="ohlc-symbol">{symbol}</span>
          <span className="ohlc-date num">
            {activeBar.date}
            {resolution === "5m" ? ` ${activeBar.time}` : ""}
          </span>
          <span className="ohlc-kv">
            <em>开</em>
            <b className={`num ${barTone}`}>{price2(activeBar.open)}</b>
          </span>
          <span className="ohlc-kv">
            <em>高</em>
            <b className={`num ${barTone}`}>{price2(activeBar.high)}</b>
          </span>
          <span className="ohlc-kv">
            <em>低</em>
            <b className={`num ${barTone}`}>{price2(activeBar.low)}</b>
          </span>
          <span className="ohlc-kv">
            <em>收</em>
            <b className={`num ${barTone}`}>{price2(activeBar.close)}</b>
          </span>
          {barChange ? (
            <span className={`num ${barTone}`}>
              {barChange.diff >= 0 ? "+" : ""}
              {barChange.pct.toFixed(2)}%
            </span>
          ) : null}
          {activeBar.volume !== undefined ? (
            <span className="ohlc-kv">
              <em>量</em>
              <b className="num">{formatVolume(activeBar.volume)}</b>
            </span>
          ) : null}
          <span className="ohlc-kv">
            <em>持仓</em>
            <b className="num" data-testid="chart-position">
              {positionLabel(activeBar.position)}
            </b>
          </span>
          {activeBar.pnlB !== undefined ? (
            <span className="ohlc-kv">
              <em>累计盈亏</em>
              <b className={`num ${activeBar.pnlB >= 0 ? "up" : "down"}`}>
                {signedMoney(activeBar.pnlB)}
              </b>
            </span>
          ) : null}
        </div>
      ) : null}
      <div
        ref={ref}
        className="chart chart-kline"
        data-testid="kline-chart"
        data-bars={bars.length}
        data-fills={fills.length}
        data-resolution={resolution}
        aria-label="K 线与买卖点主图"
      />
    </div>
  );
}

export function OverviewChart({
  days,
  mode,
  selectedDay,
  reference,
  onSelectDay,
}: {
  days: OverviewDay[];
  mode: "pnl" | "delta" | "draw";
  selectedDay: string | null;
  reference: OverviewDay[] | null;
  onSelectDay?: (date: string) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesARef = useRef<ISeriesApi<"Line"> | null>(null);
  const seriesBRef = useRef<ISeriesApi<"Line"> | null>(null);
  const seriesRefRef = useRef<ISeriesApi<"Line"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const onSelectRef = useRef(onSelectDay);

  useEffect(() => {
    onSelectRef.current = onSelectDay;
  }, [onSelectDay]);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const chart = createChart(node, {
      height: 440,
      width: node.clientWidth,
      layout,
      rightPriceScale: { borderColor: TV_THEME.border },
      timeScale: { borderColor: TV_THEME.border },
      grid: {
        vertLines: { color: TV_THEME.grid },
        horzLines: { color: TV_THEME.grid },
      },
      crosshair: {
        vertLine: {
          color: TV_THEME.crosshair,
          style: 2,
          labelBackgroundColor: TV_THEME.crosshairLabel,
        },
        horzLine: {
          color: TV_THEME.crosshair,
          style: 2,
          labelBackgroundColor: TV_THEME.crosshairLabel,
        },
      },
    });
    const seriesA = chart.addSeries(LineSeries, {
      color: TV_THEME.benchmark,
      lineWidth: 2,
    });
    const seriesB = chart.addSeries(LineSeries, {
      color: TV_THEME.bull,
      lineWidth: 2,
    });
    const seriesReference = chart.addSeries(LineSeries, {
      color: TV_THEME.amber,
      lineWidth: 2,
      lineStyle: 2,
    });
    const markers = createSeriesMarkers(seriesB);
    chart.subscribeClick((param) => {
      const clicked = timeToDateString(param.time);
      if (clicked && onSelectRef.current) {
        onSelectRef.current(clicked);
      }
    });
    chartRef.current = chart;
    seriesARef.current = seriesA;
    seriesBRef.current = seriesB;
    seriesRefRef.current = seriesReference;
    markersRef.current = markers;

    const observer = new ResizeObserver(() => {
      if (node.clientWidth > 0) {
        chart.applyOptions({ width: node.clientWidth });
      }
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      seriesARef.current = null;
      seriesBRef.current = null;
      seriesRefRef.current = null;
      markersRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    const seriesA = seriesARef.current;
    const seriesB = seriesBRef.current;
    const seriesReference = seriesRefRef.current;
    const markers = markersRef.current;
    if (!chart || !seriesA || !seriesB || !seriesReference || !markers) return;

    const priceFormat =
      mode === "draw"
        ? {
            type: "custom" as const,
            formatter: (v: number) => `${v.toFixed(2)}%`,
          }
        : {
            type: "custom" as const,
            formatter: (v: number) => {
              const sign = v < 0 ? "-" : "";
              return `${sign}$${Math.abs(v).toFixed(2)}`;
            },
          };

    seriesA.applyOptions({ priceFormat });
    seriesB.applyOptions({
      color: mode === "draw" ? TV_THEME.bear : TV_THEME.bull,
      priceFormat,
    });
    seriesReference.applyOptions({ priceFormat });

    if (mode === "delta") {
      seriesA.setData([]);
      seriesB.setData(
        days.map((day) => ({ time: day.date as Time, value: day.delta })),
      );
      seriesReference.setData(
        reference
          ? reference.map((day) => ({
              time: day.date as Time,
              value: day.delta,
            }))
          : [],
      );
    } else if (mode === "draw") {
      seriesA.setData(
        days.map((day) => ({
          time: day.date as Time,
          value: -day.periodDrawA,
        })),
      );
      seriesB.setData(
        days.map((day) => ({
          time: day.date as Time,
          value: -day.periodDrawB,
        })),
      );
      seriesReference.setData(
        reference
          ? reference.map((day) => ({
              time: day.date as Time,
              value: -day.periodDrawB,
            }))
          : [],
      );
    } else {
      seriesA.setData(
        days.map((day) => ({ time: day.date as Time, value: day.pnlA })),
      );
      seriesB.setData(
        days.map((day) => ({ time: day.date as Time, value: day.pnlB })),
      );
      seriesReference.setData(
        reference
          ? reference.map((day) => ({
              time: day.date as Time,
              value: day.pnlB,
            }))
          : [],
      );
    }

    const selected = selectedDay
      ? days.find((item) => item.date === selectedDay)
      : undefined;
    markers.setMarkers(
      selected
        ? [
            {
              time: selected.date as Time,
              position: "aboveBar",
              color: TV_THEME.amber,
              shape: "circle",
              size: 1,
              text: selected.date,
            },
          ]
        : [],
    );

    if (days.length > 0) {
      chart.timeScale().fitContent();
    }
  }, [days, mode, reference, selectedDay]);

  return (
    <div
      ref={ref}
      className="chart chart-overview"
      data-testid="overview-chart"
      data-overlay={reference ? "true" : "false"}
      aria-label="回测表现"
    />
  );
}

export function ReviewChart({
  date,
  bars,
  events,
  selected,
  onClickChart,
}: {
  date: string;
  bars: Bar[];
  events: TradeEvent[];
  selected: number | null;
  onClickChart?: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candlesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const positionRef = useRef<ISeriesApi<"Line"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const onClickRef = useRef(onClickChart);
  const previousDateRef = useRef<string | null>(null);

  useEffect(() => {
    onClickRef.current = onClickChart;
  }, [onClickChart]);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const chart = createChart(node, {
      height: 320,
      width: node.clientWidth,
      layout,
      rightPriceScale: { borderColor: TV_THEME.border },
      timeScale: {
        borderColor: TV_THEME.border,
        timeVisible: true,
        secondsVisible: false,
      },
      grid: {
        vertLines: { color: TV_THEME.grid },
        horzLines: { color: TV_THEME.grid },
      },
      crosshair: {
        vertLine: {
          color: TV_THEME.crosshair,
          style: 2,
          labelBackgroundColor: TV_THEME.crosshairLabel,
        },
        horzLine: {
          color: TV_THEME.crosshair,
          style: 2,
          labelBackgroundColor: TV_THEME.crosshairLabel,
        },
      },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: TV_THEME.bull,
      downColor: TV_THEME.bear,
      borderUpColor: TV_THEME.bull,
      borderDownColor: TV_THEME.bear,
      wickUpColor: TV_THEME.bull,
      wickDownColor: TV_THEME.bear,
    });
    const position = chart.addSeries(
      LineSeries,
      {
        color: TV_THEME.benchmark,
        lineWidth: 2,
        lineType: LineType.WithSteps,
        priceFormat: { type: "custom", formatter: positionLabel },
      },
      1,
    );
    const markers = createSeriesMarkers(candles);
    chart.subscribeClick(() => {
      onClickRef.current?.();
    });
    chartRef.current = chart;
    candlesRef.current = candles;
    positionRef.current = position;
    markersRef.current = markers;

    const observer = new ResizeObserver(() => {
      if (node.clientWidth > 0) {
        chart.applyOptions({ width: node.clientWidth });
      }
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      candlesRef.current = null;
      positionRef.current = null;
      markersRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    const candles = candlesRef.current;
    const position = positionRef.current;
    const markers = markersRef.current;
    if (!chart || !candles || !position || !markers) return;

    const stamp = (bar: Bar) =>
      etWallClockAsUtc(reviewStamp(date, bar)) as UTCTimestamp;

    candles.setData(
      bars.map((bar) => ({
        time: stamp(bar),
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      })),
    );
    position.setData(
      bars.map((bar) => ({
        time: stamp(bar),
        value: bar.position,
      })),
    );

    const points: SeriesMarker<Time>[] = events
      .filter((event) => event.kind === "fill" && bars[event.barIndex])
      .map((event) => ({
        time: stamp(bars[event.barIndex]) as UTCTimestamp,
        position: event.side === "BUY" ? "belowBar" : "aboveBar",
        color:
          event.orderId === selected
            ? TV_THEME.amber
            : event.side === "BUY"
              ? TV_THEME.bull
              : TV_THEME.bear,
        shape: event.side === "BUY" ? "arrowUp" : "arrowDown",
        size: event.orderId === selected ? 2 : 1,
      }));
    markers.setMarkers(points);

    const chosenEvent =
      selected !== null
        ? (events.find(
            (event) => event.orderId === selected && event.kind === "fill",
          ) ?? events.find((event) => event.orderId === selected))
        : undefined;

    if (
      chosenEvent &&
      bars.length > 0 &&
      chosenEvent.barIndex < bars.length &&
      bars.length > 20
    ) {
      const from = Math.max(0, chosenEvent.barIndex - 12);
      const to = Math.min(bars.length - 1, chosenEvent.barIndex + 12);
      chart.timeScale().setVisibleLogicalRange({ from, to });
    } else if (previousDateRef.current !== date || bars.length <= 20) {
      chart.timeScale().fitContent();
    }
    previousDateRef.current = date;
  }, [bars, date, events, selected]);

  return (
    <div
      ref={ref}
      className="chart chart-review"
      data-testid="review-chart"
      data-visible-bars={bars.length}
      data-bar-dates={[...new Set(bars.map((bar) => bar.date ?? date))].join(
        ",",
      )}
      data-selected-order={selected ?? ""}
      aria-label="交易复盘 K 线与持仓"
    />
  );
}
