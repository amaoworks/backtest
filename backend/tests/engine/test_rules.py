from collections.abc import Callable
from dataclasses import replace
from datetime import date
from functools import partial
from typing import Literal

import pytest
from pydantic import ValidationError

from backtest.data.snapshot import Snapshot
from backtest.engine.base import BacktestError, Engine, Event, RawResult
from backtest.engine.intraday import round_cents
from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.strategies.schemas import (
    BuyHold,
    IntradayParameters,
    IntradayT,
    RunConfig,
    SmaCross,
    SmaParameters,
    Strategy,
)

from .samples import candle, scenario

SMA = SmaCross(params=SmaParameters(fast=1, slow=2))


def run(
    snapshot: Snapshot,
    strategy: Strategy = SMA,
    *,
    start_index: int = 0,
    slip: float = 2,
    capital: float = 25000,
    engine: Engine,
) -> RawResult:
    config = RunConfig(
        start=snapshot.bars[start_index].trading_date,
        end=snapshot.bars[-1].trading_date,
        capital=capital,
        slippage_bps=slip,
        strategy=strategy,
    )
    return engine.run(snapshot, config)


@pytest.fixture(
    params=[ReferenceEngine(), NautilusEngine()], ids=["reference", "nautilus"]
)
def run_case(request: pytest.FixtureRequest) -> Callable[..., RawResult]:
    return partial(run, engine=request.param)


def intraday_strategy(
    fill_rule: Literal["touch", "through"] = "touch",
) -> IntradayT:
    return IntradayT(
        params=IntradayParameters(base_shares=0, order_shares=1, fill_rule=fill_rule)
    )


def events(result: RawResult) -> list[Event]:
    return [event for day in result.days for event in day.events]


def test_s01_signal_fills_at_next_open(run_case: Callable[..., RawResult]) -> None:
    market = scenario([candle(100), candle(99), candle(101), candle(112, opening=110)])
    result = run_case(market)
    (signal,) = result.days[2].events
    (fill,) = result.days[3].events
    assert signal.reason_code == "SIGNAL_ENTRY"
    assert signal.price == 101
    assert fill.reason_code == "NEXT_OPEN_FILL"
    assert fill.order_id == signal.order_id
    assert fill.price == pytest.approx(110 * 1.0002)
    assert fill.quantity < signal.quantity


def test_s02_final_bar_has_no_submit(run_case: Callable[..., RawResult]) -> None:
    market = scenario([candle(100), candle(99), candle(101)])
    assert not events(run_case(market))


def test_s03_warmup_is_read_only(run_case: Callable[..., RawResult]) -> None:
    market = scenario([candle(100), candle(99), candle(101), candle(103), candle(104)])
    at_signal = run_case(market, start_index=2)
    after_signal = run_case(market, start_index=3)
    assert [event.reason_code for event in events(at_signal)] == [
        "SIGNAL_ENTRY",
        "NEXT_OPEN_FILL",
    ]
    assert at_signal.warnings == ("预热不足 1 根",)
    assert not events(after_signal)
    assert not after_signal.warnings
    assert after_signal.days[0].date == market.bars[3].trading_date


@pytest.mark.parametrize(
    ("opening", "code"), [(90, "STOP_GAP"), (110, "TAKE_PROFIT_GAP")]
)
def test_s04_gap_exits_at_open(
    opening: float, code: str, run_case: Callable[..., RawResult]
) -> None:
    risk = SmaCross(
        params=SmaParameters(fast=1, slow=2, stop_loss_pct=5, take_profit_pct=5)
    )
    market = scenario(
        [
            candle(100),
            candle(99),
            candle(101),
            candle(101, opening=100),
            candle(100, opening=opening),
        ]
    )
    last = events(run_case(market, risk))[-1]
    assert last.reason_code == code
    assert last.price == pytest.approx(opening * 0.9998)


@pytest.mark.parametrize(
    ("low", "high", "code", "factor"),
    [
        (90, 110, "STOP_FIRST", 0.95),
        (90, 102, "STOP_HIT", 0.95),
        (99, 110, "TAKE_PROFIT_HIT", 1.05),
    ],
)
def test_s05_same_bar_exit_priority(
    low: float,
    high: float,
    code: str,
    factor: float,
    run_case: Callable[..., RawResult],
) -> None:
    risk = SmaCross(
        params=SmaParameters(fast=1, slow=2, stop_loss_pct=5, take_profit_pct=5)
    )
    market = scenario(
        [candle(100), candle(99), candle(101), candle(100, low=low, high=high)]
    )
    result = run_case(market, risk)
    buy, sell = result.days[-1].events
    assert buy.reason_code == "NEXT_OPEN_FILL"
    assert sell.reason_code == code
    assert sell.price == pytest.approx(buy.price * factor * 0.9998)
    assert result.days[-1].bars[0].position == 0


def test_s06_stop_can_be_followed_by_buy_signal_at_close(
    run_case: Callable[..., RawResult],
) -> None:
    risk = SmaCross(params=SmaParameters(fast=1, slow=2, stop_loss_pct=5))
    market = scenario(
        [
            candle(100),
            candle(99),
            candle(101),
            candle(101),
            candle(102, opening=100, low=90),
            candle(103),
        ]
    )
    result = run_case(market, risk)
    assert [event.reason_code for event in result.days[4].events] == [
        "STOP_HIT",
        "SIGNAL_ENTRY",
    ]
    assert result.days[5].events[0].reason_code == "NEXT_OPEN_FILL"


def test_s07_buy_expires_on_third_later_bar(run_case: Callable[..., RawResult]) -> None:
    market = scenario([candle(100)] * 6, "5m")
    submitted, expired, *_ = events(run_case(market, intraday_strategy()))
    assert (submitted.reason_code, submitted.bar_index) == ("T_BUY_SUBMIT", 0)
    assert (expired.reason_code, expired.bar_index) == ("T_BUY_EXPIRE", 3)
    assert submitted.order_id == expired.order_id


def test_s08_touch_and_through_are_distinct(run_case: Callable[..., RawResult]) -> None:
    market = scenario(
        [candle(100), candle(100, low=99.94), candle(100), candle(100)], "5m"
    )
    touch = events(run_case(market, intraday_strategy("touch")))
    through = events(run_case(market, intraday_strategy("through")))
    assert touch[1].reason_code == "T_BUY_FILL"
    assert touch[1].bar_index == 1
    assert all(event.kind != "fill" for event in through)


def test_s09_gap_still_fills_at_limit(run_case: Callable[..., RawResult]) -> None:
    market = scenario([candle(100), candle(99.8), candle(100)], "5m")
    fill = events(run_case(market, intraday_strategy()))[1]
    assert fill.reason_code == "T_BUY_FILL"
    assert fill.price == 99.94


def test_s10_sell_becomes_eligible_on_the_following_bar(
    run_case: Callable[..., RawResult],
) -> None:
    market = scenario(
        [
            candle(100),
            candle(100, high=105, low=99.8),
            candle(100, high=105),
            candle(100),
        ],
        "5m",
    )
    _, bought, submitted, sold = events(run_case(market, intraday_strategy()))
    assert bought.bar_index == submitted.bar_index == 1
    assert sold.reason_code == "T_SELL_FILL"
    assert sold.bar_index == 2
    assert sold.price == 100.07


def test_s11_last_bar_cancels_and_flattens_incremental_position(
    run_case: Callable[..., RawResult],
) -> None:
    strategy = IntradayT(
        params=IntradayParameters(
            base_shares=2,
            order_shares=1,
            fill_rule="touch",
            cost_cents=1,
        )
    )
    market = scenario([candle(100), candle(100, low=99.8), candle(101, high=105)], "5m")
    raw = run_case(market, strategy)
    canceled, flattened = raw.days[0].events[-2:]
    assert canceled.reason_code == "EOD_CANCEL"
    assert flattened.reason_code == "EOD_FLATTEN"
    assert canceled.bar_index == flattened.bar_index == 2
    assert flattened.price == pytest.approx(101 * 0.9998)
    assert flattened.fee == pytest.approx(flattened.price * 0.0001 + 0.005)
    assert raw.days[0].bars[-1].position == 2


def test_s12_penultimate_bar_does_not_open_a_new_order(
    run_case: Callable[..., RawResult],
) -> None:
    market = scenario([candle(100), candle(45), candle(45)], "5m")
    assert not events(run_case(market, intraday_strategy(), capital=50))


def test_s13_rounds_half_cent_up() -> None:
    assert round_cents(100.005) == 100.01
    assert round_cents(100.004) == 100.0


def test_open_gap_can_cancel_previously_affordable_buy(
    run_case: Callable[..., RawResult],
) -> None:
    market = scenario([candle(100), candle(99), candle(101), candle(120)])
    submitted, canceled = events(run_case(market, capital=110))
    assert canceled.reason_code == "INSUFFICIENT_CASH"
    assert canceled.order_id == submitted.order_id
    assert canceled.quantity == submitted.quantity == 1


def test_validates_snapshot_order_dates_and_strategy_period(
    run_case: Callable[..., RawResult],
) -> None:
    daily = scenario([candle(100), candle(101)])
    with pytest.raises(BacktestError, match="5 分钟") as unsupported:
        run_case(daily, IntradayT())
    assert unsupported.value.code == "VALIDATION_ERROR"
    with pytest.raises(BacktestError, match="升序"):
        run_case(replace(daily, bars=(daily.bars[0], *daily.bars)))
    engine = ReferenceEngine()
    future = RunConfig(
        start=date(2027, 1, 1), end=date(2027, 1, 2), capital=100, strategy=BuyHold()
    )
    with pytest.raises(BacktestError, match="没有行情") as missing:
        engine.run(daily, future)
    assert missing.value.code == "DATA_INSUFFICIENT"
    short = scenario([candle(100)] * 2, "5m")
    with pytest.raises(BacktestError, match="三根"):
        run_case(short, IntradayT())
    far = future.model_copy(update={"end": date(2028, 1, 4), "strategy": BuyHold()})
    with pytest.raises(BacktestError, match="366"):
        engine.run(short, far)


def test_parameters_reject_inapplicable_values() -> None:
    with pytest.raises(ValidationError, match="短均线"):
        SmaParameters(fast=10, slow=10)
    with pytest.raises(ValidationError, match="底仓"):
        IntradayParameters(base_shares=101, max_shares=100)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        BuyHold.model_validate({"params": {"stop_loss_pct": 2}})
    with pytest.raises(ValidationError, match="multiple_of"):
        IntradayParameters(cost_cents=0.2)
    with pytest.raises(ValidationError, match="开始日期"):
        RunConfig(
            start=date(2026, 4, 8),
            end=date(2026, 4, 6),
            capital=100,
            strategy=BuyHold(),
        )
