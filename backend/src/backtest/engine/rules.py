from dataclasses import replace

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
from backtest.strategies.schemas import SmaParameters


def average_series(closes: tuple[float, ...], period: int) -> list[float | None]:
    values: list[float | None] = []
    total = 0.0
    for index, close in enumerate(closes):
        total += close
        if index >= period:
            total -= closes[index - period]
        values.append(total / period if index + 1 >= period else None)
    return values


def crosses(
    fast: list[float | None], slow: list[float | None], index: int
) -> Side | None:
    if index == 0:
        return None
    previous_fast, previous_slow = fast[index - 1], slow[index - 1]
    current_fast, current_slow = fast[index], slow[index]
    if (
        previous_fast is None
        or previous_slow is None
        or current_fast is None
        or current_slow is None
    ):
        return None
    if previous_fast <= previous_slow and current_fast > current_slow:
        return "BUY"
    if previous_fast >= previous_slow and current_fast < current_slow:
        return "SELL"
    return None


def risk_exit(
    bar: Bar, entry: float, params: SmaParameters
) -> tuple[float, ReasonCode, str] | None:
    stop = entry * (1 - params.stop_loss_pct / 100) if params.stop_loss_pct else None
    target = (
        entry * (1 + params.take_profit_pct / 100) if params.take_profit_pct else None
    )
    if stop is not None and bar.open <= stop:
        return bar.open, "STOP_GAP", "开盘已低于止损价，按开盘价出场。"
    if target is not None and bar.open >= target:
        return bar.open, "TAKE_PROFIT_GAP", "开盘已达到止盈价，按开盘价出场。"
    if stop is not None and bar.low <= stop:
        if target is not None and bar.high >= target:
            return stop, "STOP_FIRST", "本根同时触及止损与止盈，按止损优先。"
        return stop, "STOP_HIT", "本根最低价触及止损。"
    if target is not None and bar.high >= target:
        return target, "TAKE_PROFIT_HIT", "本根最高价触及止盈。"
    return None


def execute_pending(
    ledger: Ledger, order: Order, bar_index: int, opening: float, allocation: float
) -> Event:
    price = ledger.execution.market(order.side, opening)
    if order.side == "BUY":
        quantity = ledger.execution.affordable(ledger.cash * allocation / 100, price)
        if not quantity:
            return order.event(
                "cancel",
                bar_index,
                "INSUFFICIENT_CASH",
                "开盘可用现金不足以买入一整股。",
                price=price,
            )
        order = replace(order, quantity=quantity)
    return ledger.fill(
        order, bar_index, price, "NEXT_OPEN_FILL", "按下一根 K 线开盘模拟成交。"
    )


def simulate_rules(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    params: SmaParameters | None,
) -> Simulation:
    closes = tuple(bar.close for bar in window.warmup) + tuple(
        bar.close for day in window.sessions for bar in day
    )
    fast = average_series(closes, params.fast) if params is not None else []
    slow = average_series(closes, params.slow) if params is not None else []
    capital = ledger.cash
    first_index = len(window.warmup)
    current_index = first_index
    pending: Order | None = None
    for session in window.sessions:
        events: list[Event] = []
        states: list[BarState] = []
        for bar_index, bar in enumerate(session):
            if params is None:
                if current_index == first_index and benchmark.position:
                    order = ledger.order(
                        "BUY", benchmark.price, benchmark.position, bar_index
                    )
                    events.append(
                        ledger.fill(
                            order,
                            bar_index,
                            benchmark.price,
                            "HOLD_ENTRY",
                            "买入持有，在区间首根开盘建仓。",
                        )
                    )
            else:
                if pending is not None:
                    events.append(
                        execute_pending(
                            ledger, pending, bar_index, bar.open, params.allocation_pct
                        )
                    )
                    pending = None
                if ledger.position:
                    exit_signal = risk_exit(bar, ledger.entry_price, params)
                    if exit_signal is not None:
                        raw_price, code, reason = exit_signal
                        price = ledger.execution.market("SELL", raw_price)
                        order = ledger.order("SELL", price, ledger.position, bar_index)
                        events.append(
                            ledger.fill(order, bar_index, price, code, reason)
                        )

                if current_index < len(closes) - 1:
                    signal = crosses(fast, slow, current_index)
                    side: Side = "SELL" if ledger.position else "BUY"
                    if signal == side:
                        size = ledger.position or ledger.execution.affordable(
                            ledger.cash * params.allocation_pct / 100,
                            ledger.execution.market("BUY", bar.close),
                        )
                        if size:
                            pending = ledger.order(side, bar.close, size, bar_index)
                            code = "SIGNAL_ENTRY" if side == "BUY" else "SIGNAL_EXIT"
                            events.append(
                                pending.event(
                                    "submit",
                                    bar_index,
                                    code,
                                    "收盘信号，下一根 K 线开盘模拟执行。当前价格和股数为信号时估算。",
                                )
                            )
            pnl = ledger.cash + ledger.position * bar.close - capital
            state = BarState(bar, ledger.position, benchmark.pnl(bar.close), pnl)
            states.append(state)
            current_index += 1
            day = None
            if bar_index == len(session) - 1:
                day = DayResult(session[0].trading_date, tuple(states), tuple(events))
            yield state, day
