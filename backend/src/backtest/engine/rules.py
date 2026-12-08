from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from backtest.data.snapshot import Bar
from backtest.engine.base import (
    BarState,
    BenchmarkInfo,
    DayResult,
    Event,
    ReasonCode,
    RunWindow,
    Side,
    Simulation,
)
from backtest.engine.execution import Ledger, Order

type OnBar = Callable[[Bar, int, int, list[Event]], None]
type Signal = Callable[[int, bool], Side | None]


class RiskSettings(Protocol):
    @property
    def stop_loss_pct(self) -> float: ...

    @property
    def take_profit_pct(self) -> float: ...


@dataclass(frozen=True)
class Sizing:
    cash_pct: float = 100
    cash_amount: float | None = None
    shares: int | None = None

    def quantity(self, ledger: Ledger, price: float) -> int:
        budget = ledger.cash * self.cash_pct / 100
        if self.cash_amount is not None:
            budget = min(ledger.cash, self.cash_amount)
        affordable = ledger.execution.affordable(budget, price)
        if self.shares is not None:
            return self.shares if affordable >= self.shares else 0
        return affordable


def all_bars(window: RunWindow) -> tuple[Bar, ...]:
    return window.warmup + tuple(bar for day in window.sessions for bar in day)


def risk_exit(
    bar: Bar,
    entry: float,
    params: RiskSettings,
    trailing_stop: float | None,
    *,
    short: bool = False,
    target_penetration: float = 0,
) -> tuple[float, ReasonCode, str] | None:
    sign = -1 if short else 1
    stop = (
        entry * (1 - sign * params.stop_loss_pct / 100)
        if params.stop_loss_pct
        else None
    )
    trailing = trailing_stop is not None and (
        stop is None or sign * trailing_stop > sign * stop
    )
    if trailing_stop is not None and trailing:
        stop = trailing_stop
    target = (
        entry * (1 + sign * params.take_profit_pct / 100)
        if params.take_profit_pct
        else None
    )
    if stop is not None and sign * bar.open <= sign * stop:
        relation = "高于" if short else "低于"
        if trailing:
            return (
                bar.open,
                "TRAILING_STOP_GAP",
                f"开盘已{relation}追踪止损价，按开盘价出场。",
            )
        return bar.open, "STOP_GAP", f"开盘已{relation}止损价，按开盘价出场。"
    target_threshold = None if target is None else sign * target + target_penetration
    if target_threshold is not None and sign * bar.open >= target_threshold:
        return bar.open, "TAKE_PROFIT_GAP", "开盘已达到止盈价，按开盘价出场。"
    adverse = bar.high if short else bar.low
    favorable = bar.low if short else bar.high
    target_hit = target_threshold is not None and sign * favorable >= target_threshold
    if stop is not None and sign * adverse <= sign * stop:
        if target_hit:
            return stop, "STOP_FIRST", "本根同时触及止损与止盈，按止损优先。"
        extreme = "最高价" if short else "最低价"
        if trailing:
            return stop, "TRAILING_STOP_HIT", f"本根{extreme}触及追踪止损。"
        return stop, "STOP_HIT", f"本根{extreme}触及止损。"
    if target is not None and target_hit:
        extreme = "最低价" if short else "最高价"
        return target, "TAKE_PROFIT_HIT", f"本根{extreme}触及止盈。"
    return None


def execute_pending(
    ledger: Ledger, order: Order, bar_index: int, opening: float, sizing: Sizing
) -> Event:
    price = ledger.execution.market(order.side, opening)
    if order.side == "BUY":
        quantity = sizing.quantity(ledger, price)
        if not quantity:
            reason = (
                "开盘可用现金不足以买入设定股数。"
                if sizing.shares is not None
                else "开盘可用现金不足以买入一整股。"
            )
            return order.event(
                "cancel", bar_index, "INSUFFICIENT_CASH", reason, price=price
            )
        order = replace(order, quantity=quantity)
    return ledger.fill(
        order, bar_index, price, "NEXT_OPEN_FILL", "按下一根 K 线开盘模拟成交。"
    )


def simulate_bars(
    window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, on_bar: OnBar
) -> Simulation:
    capital = ledger.cash
    index = len(window.warmup)
    for session in window.sessions:
        events: list[Event] = []
        states: list[BarState] = []
        for bar_index, bar in enumerate(session):
            on_bar(bar, index, bar_index, events)
            last = bar_index == len(session) - 1
            if last:
                ledger.accrue_borrow_fee(bar.close)
            pnl = ledger.equity(bar.close) - capital
            state = BarState(
                bar, ledger.position, benchmark.pnl(bar.close), pnl, ledger.borrow_fees
            )
            states.append(state)
            index += 1
            day = None
            if last:
                day = DayResult(session[0].trading_date, tuple(states), tuple(events))
            yield state, day


def simulate_signals(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    signal: Signal,
    sizing: Sizing,
    risk: RiskSettings,
    *,
    trailing_stop_pct: float = 0,
    max_holding_bars: int | None = None,
) -> Simulation:
    final_index = len(window.warmup) + sum(map(len, window.sessions)) - 1
    pending: Order | None = None
    entry_index = 0
    peak = 0.0

    def on_bar(bar: Bar, index: int, bar_index: int, events: list[Event]) -> None:
        nonlocal pending, entry_index, peak
        if pending is not None:
            was_flat = not ledger.position
            events.append(execute_pending(ledger, pending, bar_index, bar.open, sizing))
            pending = None
            if was_flat and ledger.position:
                entry_index = index
                peak = ledger.entry_price

        if ledger.position:
            # Only completed bars may raise the trailing stop used on this bar.
            trailing_stop = (
                peak * (1 - trailing_stop_pct / 100) if trailing_stop_pct else None
            )
            exit_signal = risk_exit(bar, ledger.entry_price, risk, trailing_stop)
            if exit_signal is not None:
                raw_price, code, reason = exit_signal
                price = ledger.execution.market("SELL", raw_price)
                order = ledger.order("SELL", price, ledger.position, bar_index)
                events.append(ledger.fill(order, bar_index, price, code, reason))
            peak = max(peak, bar.high)

        if index == final_index:
            return
        holding_limit = (
            ledger.position > 0
            and max_holding_bars is not None
            and index - entry_index + 1 >= max_holding_bars
        )
        side = "SELL" if holding_limit else signal(index, bool(ledger.position))
        if side is None:
            return
        if side == "SELL":
            size = ledger.position
        elif sizing.shares is not None:
            size = sizing.shares
        else:
            size = sizing.quantity(ledger, ledger.execution.market("BUY", bar.close))
        pending = ledger.order(side, bar.close, size, bar_index)
        code = "SIGNAL_ENTRY" if side == "BUY" else "SIGNAL_EXIT"
        reason = "收盘信号，下一根 K 线开盘模拟执行。当前价格和股数为信号时估算。"
        if holding_limit:
            code = "MAX_HOLDING_BARS"
            reason = "已达到最大持仓 K 线数，下一根 K 线开盘出场。"
        events.append(pending.event("submit", bar_index, code, reason))

    return simulate_bars(window, ledger, benchmark, on_bar)
