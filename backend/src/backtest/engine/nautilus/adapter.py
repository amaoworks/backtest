# The public Cython classes used here do not ship Python type stubs.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownVariableType=false, reportUnknownParameterType=false, reportUntypedBaseClass=false
from importlib.metadata import version
from math import isclose

from nautilus_trader.backtest.config import BacktestEngineConfig
from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.backtest.models import FeeModel, FillModel
from nautilus_trader.common.config import LoggingConfig
from nautilus_trader.model.book import OrderBook
from nautilus_trader.model.data import Bar as NautilusBar
from nautilus_trader.model.data import BarSpecification, BarType, BookOrder
from nautilus_trader.model.enums import (
    AccountType,
    BarAggregation,
    BookType,
    CurrencyType,
    OmsType,
    OrderSide,
    PriceType,
)
from nautilus_trader.model.events import OrderFilled
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import Equity, Instrument
from nautilus_trader.model.objects import QUANTITY_MAX, Currency, Money, Price, Quantity
from nautilus_trader.model.orders import Order as NautilusOrder
from nautilus_trader.trading.strategy import Strategy

from backtest.data.snapshot import Snapshot
from backtest.engine.base import (
    BacktestError,
    DayResult,
    EngineQuantityLimitError,
    RawResult,
    RunWindow,
    prepare_window,
)
from backtest.engine.execution import Fill, Order
from backtest.engine.simulation import prepare_simulation
from backtest.strategies.schemas import RunConfig

PRICE_PRECISION = 14
# The native cash account rejects negative balances, including amounts within
# the prototype's whole-share floor tolerance. This reserve covers roundoff
# in the native account. The strategy always sizes from its unpadded cash.
NATIVE_CASH_RESERVE = 1e-6
# The standard USD cash account rounds each notional to cents. The private unit is
# one dollar with extra precision, so sub-cent fills and commissions survive.
SIMULATION_USD = Currency("BTUSD", 12, 0, "Backtest USD", CurrencyType.FIAT)
Currency.register(SIMULATION_USD)


class HistoricalFillModel(FillModel):
    price: float | None = None

    def get_orderbook_for_fill_simulation(
        self,
        instrument: Instrument,
        order: NautilusOrder,
        best_bid: Price,
        best_ask: Price,
    ) -> OrderBook:
        if self.price is None:
            raise BacktestError("ENGINE_ERROR", "模拟订单缺少历史成交价。")
        book = OrderBook(instrument.id, BookType.L2_MBP)
        side = OrderSide.SELL if order.side == OrderSide.BUY else OrderSide.BUY
        book.add(
            BookOrder(side, Price(self.price, PRICE_PRECISION), order.quantity, 1), 0, 0
        )
        return book


class BacktestFeeModel(FeeModel):
    def __init__(self, fee_bps: float) -> None:
        super().__init__()
        self.rate = fee_bps / 10000
        self.extra = 0.0

    def get_commission(
        self,
        order: NautilusOrder,
        fill_qty: Quantity,
        fill_px: Price,
        instrument: Instrument,
    ) -> Money:
        fee = int(fill_qty) * (fill_px.as_double() * self.rate + self.extra)
        return Money(fee, instrument.quote_currency)


class BarStrategy(Strategy):
    def __init__(
        self, bar_type: BarType, window: RunWindow, config: RunConfig, time_offset: int
    ) -> None:
        super().__init__()
        self.bar_type = bar_type
        self.capital = config.capital
        self.time_offset = time_offset
        self.fill_model = HistoricalFillModel()
        self.fee_model = BacktestFeeModel(config.fee_bps)
        self.fills: list[OrderFilled] = []
        self.days: list[DayResult] = []
        self.benchmark, self.simulation = prepare_simulation(window, config, self.match)

    def on_start(self) -> None:
        self.subscribe_bars(self.bar_type)

    def on_bar(self, bar: NautilusBar) -> None:
        step = next(self.simulation, None)
        if step is None or step[0].bar.ts_close - self.time_offset != bar.ts_event:
            raise BacktestError("ENGINE_ERROR", "行情与回测步骤未对齐。")
        state, day = step
        instrument_id = self.bar_type.instrument_id
        account = self.cache.account_for_venue(instrument_id.venue)
        balance = account.balance_total(SIMULATION_USD) if account is not None else None
        expected_cash = self.capital + state.pnl_b - state.position * state.bar.close
        if (
            balance is None
            or not isclose(
                balance.as_double() - NATIVE_CASH_RESERVE,
                expected_cash,
                rel_tol=0,
                abs_tol=1e-6,
            )
            or self.portfolio.net_position(instrument_id) != state.position
        ):
            raise BacktestError(
                "ENGINE_ERROR", "NautilusTrader 现金或持仓与逐根记账不一致。"
            )
        if day is not None:
            self.days.append(day)

    def match(self, order: Order, price: float, extra: float) -> Fill:
        instrument_id = self.bar_type.instrument_id
        size = order.quantity
        if order.side == "BUY":
            size += int(self.portfolio.net_position(instrument_id))
        if size > QUANTITY_MAX:
            raise EngineQuantityLimitError("委托或持仓股数超过 NautilusTrader 上限。")
        self.fill_model.price = price
        self.fee_model.extra = extra
        self.fills.clear()
        side = OrderSide.BUY if order.side == "BUY" else OrderSide.SELL
        native_order = self.order_factory.market(
            instrument_id=instrument_id,
            order_side=side,
            quantity=Quantity(order.quantity, 0),
        )
        self.submit_order(native_order)
        if (
            len(self.fills) != 1
            or self.fills[0].client_order_id != native_order.client_order_id
        ):
            raise BacktestError(
                "ENGINE_ERROR",
                f"模拟订单 {order.id} 未完整成交（{native_order.status}）。",
            )
        fill = self.fills[0]
        return Fill(
            fill.last_px.as_double(), int(fill.last_qty), fill.commission.as_double()
        )

    def on_order_filled(self, event: OrderFilled) -> None:
        self.fills.append(event)


class NautilusEngine:
    name = "nautilus"
    version = version("nautilus-trader")

    def run(self, snapshot: Snapshot, config: RunConfig) -> RawResult:
        window = prepare_window(snapshot, config)
        venue = Venue("SIM")
        symbol = Symbol(snapshot.symbol)
        instrument_id = InstrumentId(symbol, venue)
        instrument = Equity(
            instrument_id=instrument_id,
            raw_symbol=symbol,
            currency=SIMULATION_USD,
            price_precision=PRICE_PRECISION,
            price_increment=Price(10**-PRICE_PRECISION, PRICE_PRECISION),
            lot_size=Quantity(1, 0),
            ts_event=0,
            ts_init=0,
        )
        if snapshot.period == "5m":
            specification = BarSpecification(5, BarAggregation.MINUTE, PriceType.LAST)
        else:
            specification = BarSpecification(1, BarAggregation.DAY, PriceType.LAST)
        bar_type = BarType(instrument_id, specification)
        time_offset = min(0, window.sessions[0][0].ts_close - 1)
        strategy = BarStrategy(bar_type, window, config, time_offset)
        engine = BacktestEngine(
            BacktestEngineConfig(
                logging=LoggingConfig(bypass_logging=True),
                run_analysis=False,
            )
        )
        try:
            engine.add_venue(
                venue=venue,
                oms_type=OmsType.NETTING,
                account_type=AccountType.CASH,
                starting_balances=[
                    Money(config.capital + NATIVE_CASH_RESERVE, SIMULATION_USD)
                ],
                base_currency=SIMULATION_USD,
                fill_model=strategy.fill_model,
                fee_model=strategy.fee_model,
                use_message_queue=False,
            )
            engine.add_instrument(instrument)
            bars = [
                NautilusBar(
                    bar_type,
                    Price(bar.open, PRICE_PRECISION),
                    Price(bar.high, PRICE_PRECISION),
                    Price(bar.low, PRICE_PRECISION),
                    Price(bar.close, PRICE_PRECISION),
                    Quantity(max(1, int(bar.volume or 0)), 0),
                    bar.ts_close - time_offset,
                    bar.ts_close - time_offset,
                )
                for day in window.sessions
                for bar in day
            ]
            engine.add_data(bars)
            engine.add_strategy(strategy)
            engine.run()
            if len(strategy.days) != len(window.sessions):
                raise BacktestError("ENGINE_ERROR", "NautilusTrader 未返回完整交易日。")
            return RawResult(tuple(strategy.days), strategy.benchmark, window.warnings)
        finally:
            engine.dispose()
