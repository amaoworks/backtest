from dataclasses import dataclass, field
from math import floor, isclose, ulp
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
class ShortSettings:
    initial_margin_pct: float = 100.0
    borrow_fee_apr: float = 0.0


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

    def affordable_short(
        self, equity: float, price: float, margin_rate: float, extra: float = 0
    ) -> int:
        return max(
            0,
            floor(
                (equity + CASH_TOLERANCE)
                / (price * margin_rate + self.fee(price, 1, extra))
            ),
        )

    def benchmark(
        self,
        first_open: float,
        capital: float,
        shares: int | None,
        margin_rate: float = 1,
    ) -> BenchmarkInfo:
        if shares is not None and shares < 0:
            price = self.market("SELL", first_open)
            size = -shares
            if size > self.affordable_short(capital, price, margin_rate):
                raise BacktestError(
                    "INSUFFICIENT_CAPITAL",
                    "初始资金不足以满足空头底仓的初始保证金要求。",
                )
            return BenchmarkInfo(
                shares, price, self.fee(price, size) - size * price, True
            )
        price = self.market("BUY", first_open)
        size = self.affordable(capital, price) if shares is None else shares
        cost = size * price + self.fee(price, size)
        if cost > capital + CASH_TOLERANCE:
            raise BacktestError(
                "INSUFFICIENT_CAPITAL", "初始资金不足以买入设定的底仓。"
            )
        return BenchmarkInfo(size, price, cost, shares is not None)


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
    initial_margin_pct: float = 100.0
    borrow_fee_apr: float = 0.0
    position: int = field(init=False, default=0)
    cost_basis: float = field(init=False, default=0)
    entry_price: float = field(init=False, default=0)
    order_id: int = field(init=False, default=0)
    borrow_fees: float = field(init=False, default=0)

    def __post_init__(self) -> None:
        if (
            not 50 <= self.initial_margin_pct <= 200
            or not 0 <= self.borrow_fee_apr <= 50
        ):
            raise BacktestError(
                "VALIDATION_ERROR", "初始保证金率或年化融券费率超出范围。"
            )

    @property
    def margin_rate(self) -> float:
        return self.initial_margin_pct / 100

    def equity(self, mark: float) -> float:
        return self.cash + self.position * mark

    def can_fill(self, side: Side, quantity: int, price: float, fee: float) -> bool:
        change = quantity if side == "BUY" else -quantity
        position = self.position + change
        if position < min(0, self.position):
            required = -position * price * self.margin_rate
            return self.equity(price) - fee + CASH_TOLERANCE >= required
        if position > max(0, self.position):
            # Keep the whole-share sizing boundary at large cash balances.
            tolerance = max(CASH_TOLERANCE, 2 * ulp(self.cash))
            return self.cash - (change * price + fee) >= -tolerance
        return True

    def accrue_borrow_fee(self, close: float) -> float:
        # One ACT/365 charge per observed session close, including the last.
        fee = max(0, -self.position) * close * (self.borrow_fee_apr / 100 / 365)
        self.debit_borrow_fee(fee)
        return fee

    def debit_borrow_fee(self, fee: float) -> None:
        self.cash -= fee
        self.borrow_fees += fee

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
        # Use the requested values after validating the native fill. Fixed-point
        # conversion must not change the simulation arithmetic or results.
        return Fill(price, order.quantity, fee)

    def fill(
        self,
        order: Order,
        bar_index: int,
        price: float,
        code: ReasonCode,
        reason: str,
        extra: float = 0,
    ) -> Event:
        fee = self.execution.fee(price, order.quantity, extra)
        if order.quantity <= 0:
            raise BacktestError("ENGINE_ERROR", "成交股数必须大于零。")
        if not self.can_fill(order.side, order.quantity, price, fee):
            raise BacktestError("INSUFFICIENT_CAPITAL", "可用现金或初始保证金不足。")
        fill = self.match_order(order, price, extra)
        return self.book(order, bar_index, fill, code, reason)

    def book(
        self, order: Order, bar_index: int, fill: Fill, code: ReasonCode, reason: str
    ) -> Event:
        # A sleeve receives an allocated fill from the already validated portfolio.
        price, fee = fill.price, fill.fee
        change = fill.quantity if order.side == "BUY" else -fill.quantity
        size = abs(self.position)
        closing = min(size, fill.quantity) if self.position * change < 0 else 0
        opening = fill.quantity - closing
        realized = None
        close_fee = 0.0
        if closing:
            basis = (
                self.cost_basis if closing == size else self.cost_basis * closing / size
            )
            close_fee = fee if not opening else fee * closing / fill.quantity
            if self.position > 0:
                realized = (price * closing - close_fee) - basis
            else:
                realized = basis - (price * closing + close_fee)
            self.cost_basis -= basis
            if closing == size:
                self.entry_price = 0
        if opening:
            open_fee = fee - close_fee
            remaining = size - closing
            self.entry_price = (
                (self.entry_price * remaining + price * opening) / (remaining + opening)
                if remaining
                else price
            )
            # Positive long basis includes entry fees; positive short basis is
            # net entry proceeds after entry fees.
            self.cost_basis += price * opening + (open_fee if change > 0 else -open_fee)
        amount = price * fill.quantity
        if order.side == "BUY":
            self.cash -= amount + fee
        else:
            self.cash += amount - fee
        self.position += change
        return order.event(
            "fill", bar_index, code, reason, price=price, fee=fee, realized_pnl=realized
        )
