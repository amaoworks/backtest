import json
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, NotRequired, TypedDict

from backtest.data.snapshot import ET, Adjustment, DataSource, Snapshot
from backtest.engine.base import (
    BarState,
    DayResult,
    Engine,
    Event,
    EventKind,
    RawResult,
    ReasonCode,
    Side,
)
from backtest.results.metrics import Summary, calculate_metrics
from backtest.strategies.schemas import STRATEGY_NAMES, Period, RunConfig


class ResultBar(TypedDict):
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: NotRequired[float]
    position: int
    pnlA: float
    pnlB: float


class ResultEvent(TypedDict):
    kind: EventKind
    side: Side
    barIndex: int
    ts: str
    price: float
    quantity: int
    orderId: int
    fee: NotRequired[float]
    realizedPnl: NotRequired[float]
    legId: NotRequired[str]
    legName: NotRequired[str]
    reasonCode: ReasonCode
    reason: str


class ResultDay(TypedDict):
    date: str
    bars: list[ResultBar]
    events: list[ResultEvent]
    legEvents: NotRequired[list[ResultEvent]]


class EngineMetadata(TypedDict):
    name: str
    version: str


class DataMetadata(TypedDict):
    source: DataSource
    symbol: str
    period: Period
    adjustment: Adjustment
    snapshotHash: str
    marketHash: str
    warmupBars: int


class ResultMetadata(TypedDict):
    jobId: str
    appVersion: str
    createdAt: str
    engine: EngineMetadata
    data: DataMetadata
    warnings: list[str]


class BacktestResult(TypedDict):
    schemaVersion: Literal[1]
    source: str
    labelA: str
    labelB: str
    timeZone: str
    granularity: Literal["daily", "intraday"]
    capital: float
    config: dict[str, object]
    compareKey: str
    benchmarkKey: str
    days: list[ResultDay]
    summary: Summary
    meta: ResultMetadata


@dataclass(frozen=True, slots=True)
class ResultContext:
    job_id: str
    app_version: str
    created_at: datetime
    snapshot_hash: str | None = None


def serialize_bar(state: BarState) -> ResultBar:
    bar = state.bar
    result: ResultBar = {
        "time": bar.time_label,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "position": state.position,
        "pnlA": state.pnl_a,
        "pnlB": state.pnl_b,
    }
    if bar.volume is not None:
        result["volume"] = bar.volume
    return result


def serialize_event(event: Event, close_time: str) -> ResultEvent:
    result: ResultEvent = {
        "kind": event.kind,
        "side": event.side,
        "barIndex": event.bar_index,
        "ts": close_time,
        "price": event.price,
        "quantity": event.quantity,
        "orderId": event.order_id,
        "reasonCode": event.reason_code,
        "reason": event.reason,
    }
    if event.fee is not None:
        result["fee"] = event.fee
    if event.realized_pnl is not None:
        result["realizedPnl"] = event.realized_pnl
    if event.leg_id is not None:
        result["legId"] = event.leg_id
    if event.leg_name is not None:
        result["legName"] = event.leg_name
    return result


def serialize_day(day: DayResult) -> ResultDay:
    result: ResultDay = {
        "date": day.date.isoformat(),
        "bars": [serialize_bar(state) for state in day.bars],
        "events": [
            serialize_event(event, day.bars[event.bar_index].bar.close_time_et())
            for event in day.events
        ],
    }
    if day.leg_events:
        result["legEvents"] = [
            serialize_event(event, day.bars[event.bar_index].bar.close_time_et())
            for event in day.leg_events
        ]
    return result


def data_config(snapshot: Snapshot) -> dict[str, str]:
    if snapshot.source == "upload" and snapshot.upload_id is not None:
        return {"source": "upload", "upload_id": snapshot.upload_id}
    return {
        "source": snapshot.source,
        "symbol": snapshot.symbol,
        "period": snapshot.period,
        "adjustment": snapshot.adjustment,
    }


def build_result(
    raw: RawResult,
    snapshot: Snapshot,
    config: RunConfig,
    engine: Engine,
    context: ResultContext,
) -> BacktestResult:
    summary, _ = calculate_metrics(raw.days, config.capital)
    market = tuple(state.bar for day in raw.days for state in day.bars)
    warmup = tuple(bar for bar in snapshot.bars if bar.trading_date < config.start)
    market_hash = snapshot.content_hash(market)
    benchmark = raw.benchmark.position if raw.benchmark.same_base else "hold"
    label_a = "A · 买入持有"
    if raw.benchmark.same_base:
        label_a = (
            "A · 持有相同空头底仓" if raw.benchmark.position < 0 else "A · 持有相同底仓"
        )
    result_config: dict[str, object] = config.model_dump(mode="json", exclude_none=True)
    result_config["data"] = data_config(snapshot)
    source = {"futu": "富途", "upload": "上传行情", "prototype": "合成样本"}[
        snapshot.source
    ]
    period = "日线" if snapshot.period == "1d" else "5 分钟"
    adjustment = {"qfq": "前复权", "none": "不复权", "unknown": "复权口径未知"}
    return {
        "schemaVersion": 1,
        "source": f"{source} · {snapshot.symbol} · {period} · {adjustment[snapshot.adjustment]}",
        "labelA": label_a,
        "labelB": f"B · {STRATEGY_NAMES[config.strategy.id]}",
        "timeZone": ET.key,
        "granularity": "daily" if snapshot.period == "1d" else "intraday",
        "capital": config.capital,
        "config": result_config,
        "compareKey": f"{market_hash}|{raw.days[0].date}|{raw.days[-1].date}|{config.capital}",
        "benchmarkKey": f"{benchmark}|{config.fee_bps}|{config.slippage_bps}",
        "days": [serialize_day(day) for day in raw.days],
        "summary": summary,
        "meta": {
            "jobId": context.job_id,
            "appVersion": context.app_version,
            "createdAt": context.created_at.isoformat(),
            "engine": {"name": engine.name, "version": engine.version},
            "data": {
                "source": snapshot.source,
                "symbol": snapshot.symbol,
                "period": snapshot.period,
                "adjustment": snapshot.adjustment,
                "snapshotHash": context.snapshot_hash
                or snapshot.content_hash(warmup + market),
                "marketHash": market_hash,
                "warmupBars": len(warmup),
            },
            "warnings": list(raw.warnings),
        },
    }


def result_json(result: BacktestResult) -> str:
    return json.dumps(
        result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
