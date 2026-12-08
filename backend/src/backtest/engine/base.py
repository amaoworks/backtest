from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from typing import TYPE_CHECKING, Literal, Protocol

from backtest.data.snapshot import Bar, Snapshot
from backtest.strategies.registry import strategies

if TYPE_CHECKING:
    from backtest.strategies.schemas import RunConfig

type Side = Literal["BUY", "SELL"]
type Direction = Literal["long", "short"]
type LegRole = Literal["base", "overlay"]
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
    "TRAILING_STOP_GAP",
    "TRAILING_STOP_HIT",
    "MAX_HOLDING_BARS",
    "BASE_POSITION",
    "T_BUY_SUBMIT",
    "T_BUY_FILL",
    "T_BUY_EXPIRE",
    "T_SELL_SUBMIT",
    "T_SELL_FILL",
    "EOD_CANCEL",
    "EOD_FLATTEN",
    "INSUFFICIENT_MARGIN",
    "COMPOSITE_NET_FILL",
    "T_ENTRY_SUBMIT",
    "T_ENTRY_FILL",
    "T_ENTRY_EXPIRE",
    "T_GATE_CANCEL",
    "ENTRY_GATE_CANCEL",
]
type ErrorCode = Literal[
    "VALIDATION_ERROR", "DATA_INSUFFICIENT", "INSUFFICIENT_CAPITAL", "ENGINE_ERROR"
]


class BacktestError(ValueError):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class EngineQuantityLimitError(BacktestError):
    def __init__(self, message: str) -> None:
        super().__init__("ENGINE_ERROR", message)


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
    leg_id: str | None = None
    leg_name: str | None = None


@dataclass(frozen=True, slots=True)
class BarState:
    bar: Bar
    position: int
    pnl_a: float
    pnl_b: float
    borrow_fees: float = 0.0


@dataclass(frozen=True, slots=True)
class LegState:
    id: str
    name: str
    role: LegRole
    direction: Direction
    position: int
    net_pnl: float
    realized_pnl: float
    total_fees: float
    fills: int
    closed: int
    wins: int


@dataclass(frozen=True, slots=True)
class DayResult:
    date: date
    bars: tuple[BarState, ...]
    events: tuple[Event, ...]
    leg_events: tuple[Event, ...] = ()
    legs: tuple[LegState, ...] | None = None


type Simulation = Iterator[tuple[BarState, DayResult | None]]


@dataclass(frozen=True, slots=True)
class BenchmarkInfo:
    position: int
    price: float
    cost: float
    same_base: bool = False

    def pnl(self, close: float) -> float:
        # For a short, cost stores the negative of the net sale proceeds.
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
    definition = strategies()[config.strategy.id]
    if snapshot.period not in definition.periods:
        raise BacktestError("VALIDATION_ERROR", definition.period_error)
    period_error = definition.parameter_period_error(
        config.strategy.params, snapshot.period
    )
    if period_error is not None:
        raise BacktestError("VALIDATION_ERROR", period_error)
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
    definition.validate_sessions(sessions)
    warmup = tuple(bar for bar in snapshot.bars if bar.trading_date < config.start)
    missing = definition.warmup_bars(config.strategy.params) - len(warmup)
    warnings = (f"预热不足 {missing} 根",) if missing > 0 else ()
    return RunWindow(warmup, sessions, warnings)
