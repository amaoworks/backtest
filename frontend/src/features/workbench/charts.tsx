import {
  CandlestickSeries,
  ColorType,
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
import { useEffect, useRef } from "react";
import { etWallClockAsUtc, reviewStamp } from "../../lib/time";
import type { Bar, OverviewDay, TradeEvent } from "./types";

const layout = {
  background: { type: ColorType.Solid, color: "#131c27" },
  textColor: "#9baec1",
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
      height: 280,
      width: node.clientWidth,
      layout,
      grid: {
        vertLines: { color: "#283545" },
        horzLines: { color: "#283545" },
      },
      crosshair: {
        vertLine: { color: "#69e6bb", style: 2 },
        horzLine: { color: "#637b92", style: 2 },
      },
    });
    const seriesA = chart.addSeries(LineSeries, {
      color: "#94acf4",
      lineWidth: 2,
    });
    const seriesB = chart.addSeries(LineSeries, {
      color: "#69e6bb",
      lineWidth: 2,
    });
    const seriesReference = chart.addSeries(LineSeries, {
      color: "#f0c984",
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
      chart.applyOptions({ width: node.clientWidth });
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
      color: mode === "delta" ? "#69e6bb" : "#69e6bb",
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
              color: "#f0c984",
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
      height: 420,
      width: node.clientWidth,
      layout,
      timeScale: { timeVisible: true, secondsVisible: false },
      grid: {
        vertLines: { color: "#283545" },
        horzLines: { color: "#283545" },
      },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: "#69e6bb",
      downColor: "#ff949e",
      borderVisible: false,
      wickUpColor: "#69e6bb",
      wickDownColor: "#ff949e",
    });
    const position = chart.addSeries(
      LineSeries,
      {
        color: "#94acf4",
        lineWidth: 2,
        lineType: LineType.WithSteps,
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
      chart.applyOptions({ width: node.clientWidth });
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
            ? "#f0c984"
            : event.side === "BUY"
              ? "#69e6bb"
              : "#ff949e",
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
