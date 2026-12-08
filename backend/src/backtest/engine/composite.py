from dataclasses import dataclass, field, replace
from math import fsum

from backtest.data.snapshot import Bar
from backtest.engine.base import (
    BarState,
    BenchmarkInfo,
    DayResult,
    Event,
    LegState,
    ReasonCode,
    RunWindow,
    Side,
    Simulation,
)
from backtest.engine.execution import Fill, Ledger, Order
from backtest.engine.rules import RiskSettings, Signal, all_bars, risk_exit
from backtest.strategies import (
    bollinger,
    breakout,
    rsi_reversion,
    rule_builder,
    sma_cross,
)
from backtest.strategies.composite import (
    CompositeLeg,
    CompositeParameters,
    Hold,
    TTrade,
    TTradeParameters,
    quantity,
)
from backtest.strategies.indicators import Series, average_series

NEXT_OPEN = "按下一根 K 线开盘模拟成交。"


@dataclass(frozen=True, slots=True)
class TradeRisk:
    stop_loss_pct: float = 0
    take_profit_pct: float = 0


@dataclass(frozen=True, slots=True)
class Step:
    bar: Bar
    index: int
    bar_index: int
    session_open: float
    previous_close: float | None
    first: bool
    session_end: bool
    final: bool


@dataclass(frozen=True, slots=True)
class Intent:
    sleeve: "Sleeve"
    order: Order
    price: float
    code: ReasonCode
    reason: str

    @property
    def extra(self) -> float:
        params = self.sleeve.t_trade
        return params.cost_cents / 200 if params is not None else 0


@dataclass(slots=True)
class Sleeve:
    leg: CompositeLeg
    portfolio: Ledger
    capital: float
    gate_sma: Series | None
    signal: Signal | None = None
    risk: RiskSettings = field(default_factory=TradeRisk)
    t_trade: TTradeParameters | None = None
    trailing_stop_pct: float = 0
    max_holding_bars: int | None = None
    ledger: Ledger = field(init=False)
    pending: Order | None = None
    pending_index: int = 0
    entry_index: int = 0
    favorable: float = 0
    fees: float = 0
    realized: float = 0
    fills: int = 0
    closed: int = 0
    wins: int = 0

    def __post_init__(self) -> None:
        self.ledger = Ledger(self.portfolio.execution, 0)

    @property
    def short(self) -> bool:
        return self.leg.direction == "short"

    @property
    def entry_side(self) -> Side:
        return "SELL" if self.short else "BUY"

    @property
    def exit_side(self) -> Side:
        return "BUY" if self.short else "SELL"

    def gate_allows(self, step: Step, price: float) -> bool:
        gate = self.leg.gate
        if gate is None or gate == "always":
            return True
        if gate in ("above_prev_close", "below_prev_close"):
            limit = step.previous_close
        elif gate in ("above_session_open", "below_session_open"):
            limit = step.session_open
        else:
            limit = (
                self.gate_sma[step.index - 1]
                if self.gate_sma is not None and step.index
                else None
            )
        if limit is None:
            return False
        return price > limit if gate.startswith("above") else price < limit

    def size(self, price: float) -> int:
        extra = self.t_trade.cost_cents / 200 if self.t_trade is not None else 0
        return quantity(
            self.leg,
            self.ledger.execution,
            self.capital,
            price,
            self.portfolio.margin_rate,
            extra,
        )

    def add_event(self, events: list[Event], event: Event) -> None:
        events.append(replace(event, leg_id=self.leg.id, leg_name=self.leg.name))

    def reject(
        self, events: list[Event], intent: Intent, step: Step, short: bool
    ) -> None:
        code: ReasonCode = "INSUFFICIENT_MARGIN" if short else "INSUFFICIENT_CASH"
        self.add_event(
            events,
            intent.order.event(
                "cancel",
                step.bar_index,
                code,
                "组合购买力不足，撤销本腿订单。",
                price=intent.price,
            ),
        )

    def record(
        self, intent: Intent, fill: Fill, step: Step, events: list[Event]
    ) -> None:
        if not self.ledger.position:
            self.entry_index = step.index
            self.favorable = fill.price
        event = self.ledger.book(
            intent.order, step.bar_index, fill, intent.code, intent.reason
        )
        self.fills += 1
        self.fees += fill.fee
        if event.realized_pnl is not None:
            self.realized += event.realized_pnl
            self.closed += 1
            self.wins += int(event.realized_pnl > 1e-8)
        self.add_event(events, event)

    def state(self, close: float) -> LegState:
        borrow = self.ledger.borrow_fees
        return LegState(
            self.leg.id,
            self.leg.name,
            self.leg.role,
            self.leg.direction,
            self.ledger.position,
            self.ledger.equity(close),
            self.realized - borrow,
            self.fees + borrow,
            self.fills,
            self.closed,
            self.wins,
        )

    def plan(self, step: Step, events: list[Event]) -> Intent | None:
        if isinstance(self.leg.strategy, Hold):
            if step.first and self.gate_allows(step, step.bar.open):
                price = self.ledger.execution.market(self.entry_side, step.bar.open)
                order = self.portfolio.order(
                    self.entry_side, price, self.size(price), step.bar_index
                )
                return self.executable(
                    Intent(
                        self, order, price, "HOLD_ENTRY", "按区间首根开盘建立本腿持仓。"
                    ),
                    step,
                    events,
                )
            return None

        if self.pending is not None:
            return self.plan_pending(step, events)
        if not self.ledger.position:
            return None
        return self.plan_exit(step)

    def executable(
        self, intent: Intent, step: Step, events: list[Event]
    ) -> Intent | None:
        if intent.order.quantity:
            return intent
        self.reject(events, intent, step, self.short)
        return None

    def plan_pending(self, step: Step, events: list[Event]) -> Intent | None:
        order = self.pending
        assert order is not None
        params = self.t_trade
        bar = step.bar
        code: ReasonCode = "NEXT_OPEN_FILL"
        reason = NEXT_OPEN
        raw_price = bar.open
        market = True
        if params is not None:
            if params.eod_flatten and step.session_end:
                self.cancel_pending(
                    step, events, "EOD_CANCEL", "尾盘撤销做 T 入场挂单。"
                )
                return None
            rises = params.trigger_mode == "breakout_up"
            penetration = 0.01 if params.fill_rule == "through" else 0
            threshold = order.price + (penetration if rises else -penetration)
            hit = bar.high >= threshold if rises else bar.low <= threshold
            if not hit:
                if step.final or step.index - self.pending_index >= params.expire_bars:
                    self.cancel_pending(
                        step, events, "T_ENTRY_EXPIRE", "做 T 入场挂单到期。"
                    )
                return None
            raw_price = (
                max(bar.open, order.price) if rises else min(bar.open, order.price)
            )
            # An up trigger buys on a stop or sells on a limit. A down trigger
            # buys on a limit or sells on a stop.
            market = rises == (order.side == "BUY")
            code, reason = (
                "T_ENTRY_FILL",
                "达到做 T 入场阈值，按触发价或跳空开盘价成交。",
            )
        entry = order.side == self.entry_side
        if entry and not self.gate_allows(step, raw_price):
            self.cancel_pending(
                step,
                events,
                "T_GATE_CANCEL" if params else "ENTRY_GATE_CANCEL",
                "入场时门控条件不满足，撤销订单。",
            )
            return None
        self.pending = None
        price = (
            self.ledger.execution.market(order.side, raw_price) if market else raw_price
        )
        if entry:
            order = replace(order, quantity=self.size(price))
        return self.executable(Intent(self, order, price, code, reason), step, events)

    def cancel_pending(
        self, step: Step, events: list[Event], code: ReasonCode, message: str
    ) -> None:
        assert self.pending is not None
        self.add_event(
            events, self.pending.event("cancel", step.bar_index, code, message)
        )
        self.pending = None

    def plan_exit(self, step: Step) -> Intent | None:
        sign = -1 if self.short else 1
        trailing = (
            self.favorable * (1 - sign * self.trailing_stop_pct / 100)
            if self.trailing_stop_pct
            else None
        )
        params = self.t_trade
        penetration = (
            0.01 if params is not None and params.fill_rule == "through" else 0
        )
        exit_signal = risk_exit(
            step.bar,
            self.ledger.entry_price,
            self.risk,
            trailing,
            short=self.short,
            target_penetration=penetration,
        )
        if exit_signal is None:
            if params is None or not params.eod_flatten or not step.session_end:
                return None
            exit_signal = step.bar.close, "EOD_FLATTEN", "尾盘平掉本腿附加仓位。"
        raw_price, code, reason = exit_signal
        limit = params is not None and code in ("TAKE_PROFIT_HIT", "TAKE_PROFIT_GAP")
        price = (
            raw_price
            if limit
            else self.ledger.execution.market(self.exit_side, raw_price)
        )
        order = self.portfolio.order(
            self.exit_side, price, abs(self.ledger.position), step.bar_index
        )
        return Intent(self, order, price, code, reason)

    def on_close(self, step: Step, events: list[Event]) -> None:
        bar = step.bar
        holding = bool(self.ledger.position)
        if holding and self.trailing_stop_pct:
            self.favorable = (
                min(self.favorable, bar.low)
                if self.short
                else max(self.favorable, bar.high)
            )
        if step.final or self.pending is not None:
            return

        params = self.t_trade
        if params is not None:
            if (
                holding
                or (params.eod_flatten and step.session_end)
                or not self.gate_allows(step, bar.close)
            ):
                return
            sign = 1 if params.trigger_mode == "breakout_up" else -1
            price = bar.close * (1 + sign * params.entry_bps / 10000)
            self.pending = self.portfolio.order(
                self.entry_side, price, self.size(price), step.bar_index
            )
            self.pending_index = step.index
            self.add_event(
                events,
                self.pending.event(
                    "submit",
                    step.bar_index,
                    "T_ENTRY_SUBMIT",
                    "收盘挂出做 T 入场单，下一根起生效。",
                ),
            )
            return

        if self.signal is None:
            return
        limit = self.max_holding_bars
        holding_limit = (
            holding and limit is not None and step.index - self.entry_index + 1 >= limit
        )
        if not holding_limit and self.signal(step.index, holding) is None:
            return
        if not holding and not self.gate_allows(step, bar.close):
            return
        side = self.exit_side if holding else self.entry_side
        size = (
            abs(self.ledger.position)
            if holding
            else self.size(self.ledger.execution.market(side, bar.close))
        )
        self.pending = self.portfolio.order(side, bar.close, size, step.bar_index)
        code: ReasonCode = "SIGNAL_EXIT" if holding else "SIGNAL_ENTRY"
        reason = "收盘信号，下一根 K 线开盘模拟执行。当前价格和股数为信号时估算。"
        if holding_limit:
            code = "MAX_HOLDING_BARS"
            reason = "已达到最大持仓 K 线数，下一根 K 线开盘出场。"
        self.add_event(
            events, self.pending.event("submit", step.bar_index, code, reason)
        )


def prepare_sleeve(
    leg: CompositeLeg,
    ledger: Ledger,
    capital: float,
    window: RunWindow,
    gate_sma: Series | None,
) -> Sleeve:
    sleeve = Sleeve(leg, ledger, capital, gate_sma)
    strategy = leg.strategy
    match strategy:
        case Hold():
            pass
        case TTrade(params=params):
            sleeve.t_trade = params
            sleeve.risk = TradeRisk(
                stop_loss_pct=params.stop_bps / 100,
                take_profit_pct=params.target_bps / 100,
            )
        case sma_cross.SmaCross(params=params):
            sleeve.signal = sma_cross.build_signal(window, params)
            sleeve.risk = params
        case rsi_reversion.RsiReversion(params=params):
            sleeve.signal = rsi_reversion.build_signal(window, params)
            sleeve.risk = params
        case bollinger.Bollinger(params=params):
            sleeve.signal = bollinger.build_signal(window, params)
            sleeve.risk = params
        case breakout.Breakout(params=params):
            sleeve.signal = breakout.build_signal(window, params)
            sleeve.risk = params
        case rule_builder.RuleBuilder(params=params):
            sleeve.signal = rule_builder.build_signal(window, params)
            sleeve.risk = params.risk
            sleeve.trailing_stop_pct = params.risk.trailing_stop_pct
            sleeve.max_holding_bars = params.risk.max_holding_bars
    return sleeve


@dataclass(slots=True)
class Allocation:
    intent: Intent
    remaining: int = field(init=False)
    internal_value: float = 0

    def __post_init__(self) -> None:
        self.remaining = self.intent.order.quantity


def cross_intents(intents: list[Intent]) -> list[Allocation]:
    allocations = [Allocation(intent) for intent in intents]
    buys = [item for item in allocations if item.intent.order.side == "BUY"]
    sells = [item for item in allocations if item.intent.order.side == "SELL"]
    buy_index = sell_index = 0
    while buy_index < len(buys) and sell_index < len(sells):
        buy, sell = buys[buy_index], sells[sell_index]
        size = min(buy.remaining, sell.remaining)
        # A common transfer price keeps internal cash flows equal and opposite.
        value = size * (buy.intent.price + sell.intent.price) / 2
        for item in (buy, sell):
            item.remaining -= size
            item.internal_value += value
        buy_index += int(not buy.remaining)
        sell_index += int(not sell.remaining)
    return allocations


def settle_orders(
    ledger: Ledger,
    intents: list[Intent],
    step: Step,
    events: list[Event],
    leg_events: list[Event],
) -> None:
    for intent in intents:
        order, price, extra = intent.order, intent.price, intent.extra
        fee = ledger.execution.fee(price, order.quantity, extra)
        if not ledger.can_fill(order.side, order.quantity, price, fee):
            intent.sleeve.reject(leg_events, intent, step, order.side == "SELL")
            continue
        event = ledger.fill(
            order, step.bar_index, price, intent.code, intent.reason, extra
        )
        intent.sleeve.add_event(events, event)
        intent.sleeve.record(intent, Fill(price, order.quantity, fee), step, leg_events)


def settle_net(
    ledger: Ledger,
    intents: list[Intent],
    step: Step,
    events: list[Event],
    leg_events: list[Event],
) -> None:
    while intents:
        if len(intents) == 1:
            settle_orders(ledger, intents, step, events, leg_events)
            return
        allocations = cross_intents(intents)
        external = [item for item in allocations if item.remaining]
        if not external:
            break
        side = external[0].intent.order.side
        size = sum(item.remaining for item in external)
        price = fsum(item.intent.price * item.remaining for item in external) / size
        extra = fsum(item.intent.extra * item.remaining for item in external) / size
        fee = ledger.execution.fee(price, size, extra)
        if ledger.can_fill(side, size, price, fee):
            order = ledger.order(side, price, size, step.bar_index)
            event = ledger.fill(
                order,
                step.bar_index,
                price,
                "COMPOSITE_NET_FILL",
                "按同根 K 线各腿净额成交。",
                extra,
            )
            if len(external) == 1:
                external[0].intent.sleeve.add_event(events, event)
            else:
                events.append(event)
            break
        # Cancel whole intents with portfolio-opening priority last. Recompute
        # the crosses, since removing an order can free a different leg's size.
        same_side = [intent for intent in intents if intent.order.side == side]
        rejected = next(
            (
                intent
                for intent in reversed(same_side)
                if not intent.sleeve.ledger.position
            ),
            same_side[-1],
        )
        rejected.sleeve.reject(leg_events, rejected, step, side == "SELL")
        intents.remove(rejected)
    else:
        return

    for item in allocations:
        intent = item.intent
        size = intent.order.quantity
        price = (item.internal_value + intent.price * item.remaining) / size
        fee = ledger.execution.fee(intent.price, item.remaining, intent.extra)
        intent.sleeve.record(intent, Fill(price, size, fee), step, leg_events)


def simulate_composite(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    params: CompositeParameters,
) -> Simulation:
    capital = ledger.cash
    bars = all_bars(window)
    sma_by_period: dict[int, Series] = {}
    sleeves: list[Sleeve] = []
    for leg in params.legs:
        if not leg.enabled:
            continue
        period = leg.gate_sma_period
        if period is not None and period not in sma_by_period:
            sma_by_period[period] = average_series(
                tuple(bar.close for bar in bars), period
            )
        gate_sma = sma_by_period[period] if period is not None else None
        sleeves.append(prepare_sleeve(leg, ledger, capital, window, gate_sma))

    index = len(window.warmup)
    previous_close = window.warmup[-1].close if window.warmup else None
    settle = settle_net if params.netting else settle_orders
    for session in window.sessions:
        events: list[Event] = []
        leg_events: list[Event] = []
        states: list[BarState] = []
        for bar_index, bar in enumerate(session):
            session_end = bar_index == len(session) - 1
            step = Step(
                bar,
                index,
                bar_index,
                session[0].open,
                previous_close,
                index == len(window.warmup),
                session_end,
                index == len(bars) - 1,
            )
            intents = [
                intent
                for sleeve in sleeves
                if (intent := sleeve.plan(step, leg_events)) is not None
            ]
            settle(ledger, intents, step, events, leg_events)
            for sleeve in sleeves:
                sleeve.on_close(step, leg_events)
            if session_end:
                borrow = ledger.accrue_borrow_fee(bar.close)
                if borrow:
                    shorts = [
                        sleeve for sleeve in sleeves if sleeve.ledger.position < 0
                    ]
                    total_shares = -sum(sleeve.ledger.position for sleeve in shorts)
                    for sleeve in shorts:
                        sleeve.ledger.debit_borrow_fee(
                            borrow * -sleeve.ledger.position / total_shares
                        )
            state = BarState(
                bar,
                ledger.position,
                benchmark.pnl(bar.close),
                ledger.equity(bar.close) - capital,
                ledger.borrow_fees,
            )
            states.append(state)
            index += 1
            day = None
            if session_end:
                previous_close = bar.close
                day = DayResult(
                    bar.trading_date,
                    tuple(states),
                    tuple(events),
                    tuple(leg_events),
                    tuple(sleeve.state(bar.close) for sleeve in sleeves)
                    if step.final
                    else None,
                )
            yield state, day
