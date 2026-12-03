from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from typing import Literal, Protocol

from backtest.data.snapshot import Bar, Snapshot
from backtest.strategies.schemas import IntradayT, RunConfig, SmaCross

type Side = Literal["BUY", "SELL"]
type EventKind = Literal["submit", "fill", "cancel"]
type ReasonCode = Literal[
    "HOLD_ENTRY",
    "SIGNAL_ENTRY",
    "SIGNAL_EXIT",
    "NEXT_OPEN_FILL",
    "INSUFFICIENT_CASH",
    "STOP_GAP",
    "TAKE_PROFIT_GAP",
    "STOP_HIT",
    "STOP_FIRST",
    "TAKE_PROFIT_HIT",
    "BASE_POSITION",
    "T_BUY_SUBMIT",
    "T_BUY_FILL",
    "T_BUY_EXPIRE",
    "T_SELL_SUBMIT",
    "T_SELL_FILL",
    "EOD_CANCEL",
    "EOD_FLATTEN",
]
type ErrorCode = Literal[
    "VALIDATION_ERROR", "DATA_INSUFFICIENT", "INSUFFICIENT_CAPITAL", "ENGINE_ERROR"
]


class BacktestError(ValueError):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Event:
    kind: EventKind
    side: Side
    bar_index: int
    price: float
    quantity: int
    order_id: int
    reason_code: ReasonCode
    reason: str
    fee: float | None = None
    realized_pnl: float | None = None


@dataclass(frozen=True, slots=True)
class BarState:
    bar: Bar
    position: int
    pnl_a: float
    pnl_b: float


@dataclass(frozen=True, slots=True)
class DayResult:
    date: date
    bars: tuple[BarState, ...]
    events: tuple[Event, ...]


type Simulation = Iterator[tuple[BarState, DayResult | None]]


@dataclass(frozen=True, slots=True)
class BenchmarkInfo:
    position: int
    price: float
    cost: float

    def pnl(self, close: float) -> float:
        return self.position * close - self.cost


@dataclass(frozen=True, slots=True)
class RawResult:
    days: tuple[DayResult, ...]
    benchmark: BenchmarkInfo
    warnings: tuple[str, ...]


class Engine(Protocol):
    name: str
    version: str

    def run(self, snapshot: Snapshot, config: RunConfig) -> RawResult: ...


@dataclass(frozen=True, slots=True)
class RunWindow:
    warmup: tuple[Bar, ...]
    sessions: tuple[tuple[Bar, ...], ...]
    warnings: tuple[str, ...]


def prepare_window(snapshot: Snapshot, config: RunConfig) -> RunWindow:
    days = (config.end - config.start).days + 1
    limit = 366 if snapshot.period == "5m" else 7300
    if days > limit:
        raise BacktestError(
            "VALIDATION_ERROR", f"{snapshot.period} 回测区间最多 {limit} 个自然日。"
        )
    if isinstance(config.strategy, IntradayT) and snapshot.period != "5m":
        raise BacktestError("VALIDATION_ERROR", "日内做 T 需要 5 分钟行情。")
    if any(
        earlier.ts_close >= later.ts_close or earlier.trading_date > later.trading_date
        for earlier, later in zip(snapshot.bars, snapshot.bars[1:])
    ):
        raise BacktestError(
            "DATA_INSUFFICIENT", "行情必须按交易日期和时间升序排列，且结束时间唯一。"
        )

    selected = (
        bar for bar in snapshot.bars if config.start <= bar.trading_date <= config.end
    )
    sessions = tuple(
        tuple(bars) for _, bars in groupby(selected, key=lambda bar: bar.trading_date)
    )
    if not sessions:
        raise BacktestError("DATA_INSUFFICIENT", "所选日期没有行情。")
    if isinstance(config.strategy, IntradayT) and not any(
        len(day) >= 3 for day in sessions
    ):
        raise BacktestError("VALIDATION_ERROR", "日内做 T 至少需要一天有三根 K 线。")

    warmup = tuple(bar for bar in snapshot.bars if bar.trading_date < config.start)
    warnings: tuple[str, ...] = ()
    if isinstance(config.strategy, SmaCross):
        missing = config.strategy.params.slow + 1 - len(warmup)
        if missing > 0:
            warnings = (f"预热不足 {missing} 根",)
    return RunWindow(warmup, sessions, warnings)
