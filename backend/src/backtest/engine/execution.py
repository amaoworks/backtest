from dataclasses import dataclass, field
from math import floor, isclose
from typing import Protocol

from backtest.engine.base import (
    BacktestError,
    BenchmarkInfo,
    Event,
    EventKind,
    ReasonCode,
    Side,
)

# The prototype adds this tolerance before taking the whole-share floor.
CASH_TOLERANCE = 1e-8


@dataclass(frozen=True, slots=True)
class Execution:
    fee_rate: float
    slip_rate: float

    def market(self, side: Side, raw_price: float) -> float:
        return raw_price * (1 + self.slip_rate if side == "BUY" else 1 - self.slip_rate)

    def fee(self, price: float, quantity: int, extra: float = 0) -> float:
        return quantity * (price * self.fee_rate + extra)

    def affordable(self, cash: float, price: float, extra: float = 0) -> int:
        return max(
            0, floor((cash + CASH_TOLERANCE) / (price * (1 + self.fee_rate) + extra))
        )

    def benchmark(
        self, first_open: float, capital: float, shares: int | None
    ) -> BenchmarkInfo:
        price = self.market("BUY", first_open)
        size = self.affordable(capital, price) if shares is None else shares
        cost = size * price + self.fee(price, size)
        if cost > capital + CASH_TOLERANCE:
            raise BacktestError(
                "INSUFFICIENT_CAPITAL", "初始资金不足以买入设定的底仓。"
            )
        return BenchmarkInfo(size, price, cost)


@dataclass(frozen=True, slots=True)
class Order:
    id: int
    side: Side
    price: float
    quantity: int
    submitted_at: int

    def event(
        self,
        kind: EventKind,
        bar_index: int,
        code: ReasonCode,
        reason: str,
        *,
        price: float | None = None,
        fee: float | None = None,
        realized_pnl: float | None = None,
    ) -> Event:
        return Event(
            kind,
            self.side,
            bar_index,
            self.price if price is None else price,
            self.quantity,
            self.id,
            code,
            reason,
            fee,
            realized_pnl,
        )


@dataclass(frozen=True, slots=True)
class Fill:
    price: float
    quantity: int
    fee: float


class Match(Protocol):
    def __call__(self, order: Order, price: float, extra: float) -> Fill: ...


@dataclass(slots=True)
class Ledger:
    execution: Execution
    cash: float
    match: Match | None = None
    position: int = field(init=False, default=0)
    cost_basis: float = field(init=False, default=0)
    entry_price: float = field(init=False, default=0)
    order_id: int = field(init=False, default=0)

    def order(self, side: Side, price: float, quantity: int, bar_index: int) -> Order:
        self.order_id += 1
        return Order(self.order_id, side, price, quantity, bar_index)

    def match_order(self, order: Order, price: float, extra: float = 0) -> Fill:
        fee = self.execution.fee(price, order.quantity, extra)
        if self.match is None:
            return Fill(price, order.quantity, fee)
        fill = self.match(order, price, extra)
        if (
            fill.quantity != order.quantity
            or not isclose(fill.price, price, rel_tol=0, abs_tol=1e-6)
            or not isclose(fill.fee, fee, rel_tol=0, abs_tol=1e-6)
        ):
            raise BacktestError(
                "ENGINE_ERROR", "回测引擎的成交价、股数或费用与撮合规则不一致。"
            )
        return fill

    def fill(
        self,
        order: Order,
        bar_index: int,
        price: float,
        code: ReasonCode,
        reason: str,
        extra: float = 0,
    ) -> Event:
        fill = self.match_order(order, price, extra)
        price, fee = fill.price, fill.fee
        amount = price * fill.quantity
        realized = None
        if order.side == "BUY":
            self.cost_basis += amount + fee
            self.cash -= amount + fee
            self.entry_price = (
                (self.entry_price * self.position + amount)
                / (self.position + order.quantity)
                if self.position
                else price
            )
            self.position += order.quantity
        else:
            proceeds = amount - fee
            realized = proceeds - self.cost_basis
            self.cash += proceeds
            self.position -= order.quantity
            self.cost_basis = 0
        return order.event(
            "fill", bar_index, code, reason, price=price, fee=fee, realized_pnl=realized
        )
