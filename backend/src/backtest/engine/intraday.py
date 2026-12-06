from __future__ import annotations

from math import floor
from typing import TYPE_CHECKING

from backtest.engine.base import (
    BarState,
    BenchmarkInfo,
    DayResult,
    Event,
    RunWindow,
    Simulation,
)
from backtest.engine.execution import Ledger, Order

if TYPE_CHECKING:
    from backtest.strategies.intraday_t import IntradayParameters


def round_cents(price: float) -> float:
    return floor(price * 100 + 0.5) / 100


def simulate_intraday(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    params: IntradayParameters,
) -> Simulation:
    capital = ledger.cash
    size = min(params.order_shares, params.max_shares - params.base_shares)
    extra = params.cost_cents / 200
    penetration = 0.01 if params.fill_rule == "through" else 0
    for day_index, session in enumerate(window.sessions):
        events: list[Event] = []
        states: list[BarState] = []
        working: Order | None = None
        for bar_index, bar in enumerate(session):
            if day_index == 0 and bar_index == 0 and benchmark.position:
                order = ledger.order(
                    "BUY", benchmark.price, benchmark.position, bar_index
                )
                fill = ledger.match_order(order, benchmark.price)
                ledger.cash -= fill.price * fill.quantity + fill.fee
                events.append(
                    order.event(
                        "fill",
                        bar_index,
                        "BASE_POSITION",
                        "建两组共用的底仓，按区间首根开盘模拟成交。",
                        price=fill.price,
                        fee=fill.fee,
                    )
                )

            remaining = len(session) - 1 - bar_index
            if remaining == 0:
                if working is not None:
                    events.append(
                        working.event(
                            "cancel", bar_index, "EOD_CANCEL", "收盘前撤销剩余限价单。"
                        )
                    )
                if ledger.position:
                    price = ledger.execution.market("SELL", bar.close)
                    close_order = ledger.order(
                        "SELL", price, ledger.position, bar_index
                    )
                    events.append(
                        ledger.fill(
                            close_order,
                            bar_index,
                            price,
                            "EOD_FLATTEN",
                            "按最后一根收盘价计入滑点后平掉附加仓位。",
                            extra,
                        )
                    )
            elif working is not None:
                buy = working.side == "BUY"
                threshold = round_cents(
                    working.price + (-penetration if buy else penetration)
                )
                hit = bar.low <= threshold if buy else bar.high >= threshold
                if hit:
                    code = "T_BUY_FILL" if buy else "T_SELL_FILL"
                    events.append(
                        ledger.fill(
                            working,
                            bar_index,
                            working.price,
                            code,
                            f"本根{'最低价' if buy else '最高价'}达到 {threshold:.2f} 阈值，按限价成交。",
                            extra,
                        )
                    )
                    if buy:
                        limit = round_cents(working.price + params.target_cents / 100)
                        working = ledger.order(
                            "SELL", limit, working.quantity, bar_index
                        )
                        events.append(
                            working.event(
                                "submit",
                                bar_index,
                                "T_SELL_SUBMIT",
                                "挂出止盈卖单，下一根才参与模拟成交。",
                            )
                        )
                    else:
                        working = None
                elif buy and bar_index - working.submitted_at >= 3:
                    events.append(
                        working.event(
                            "cancel",
                            bar_index,
                            "T_BUY_EXPIRE",
                            "连续三根 K 线未达到买单成交条件。",
                        )
                    )
                    working = None
            elif size > 0 and remaining > 1:
                limit = round_cents(bar.close - params.entry_cents / 100)
                quantity = (
                    min(size, ledger.execution.affordable(ledger.cash, limit, extra))
                    if limit > 0
                    else 0
                )
                if quantity:
                    working = ledger.order("BUY", limit, quantity, bar_index)
                    events.append(
                        working.event(
                            "submit",
                            bar_index,
                            "T_BUY_SUBMIT",
                            "本根结束后挂单，下一根才参与模拟成交。",
                        )
                    )

            position = benchmark.position + ledger.position
            pnl = ledger.cash + position * bar.close - capital
            state = BarState(bar, position, benchmark.pnl(bar.close), pnl)
            states.append(state)
            day = None
            if remaining == 0:
                day = DayResult(session[0].trading_date, tuple(states), tuple(events))
            yield state, day
