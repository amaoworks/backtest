from collections.abc import Callable
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from backtest.engine.base import RawResult
from backtest.strategies.catalog import strategy_catalog
from backtest.strategies.schemas import Period, Strategy, StrategyId

from .samples import candle, scenario
from .test_rules import events
from .test_rules import run_case as run_case

STRATEGY = TypeAdapter(Strategy)


@pytest.mark.parametrize("period", ["1d", "5m"])
@pytest.mark.parametrize(
    ("strategy_id", "params", "closes", "entry", "exit"),
    [
        ("rsi_reversion", {"period": 2}, [100, 99, 98, 110, 111], 98, 110),
        (
            "bollinger",
            {"period": 3, "deviations": 1},
            [100, 100, 90, 95, 100, 102],
            90,
            95,
        ),
        ("breakout", {"period": 2}, [100, 101, 104, 101, 98, 99], 104, 98),
    ],
)
def test_close_signals_execute_at_following_open(
    strategy_id: str,
    params: dict[str, Any],
    closes: list[float],
    entry: float,
    exit: float,
    period: Period,
    run_case: Callable[..., RawResult],
) -> None:
    # Distinct opens prove execution timing without polluting prior channel extrema.
    bars = [
        candle(close, opening=close - 0.25 if index == len(closes) - 1 else close)
        for index, close in enumerate(closes)
    ]
    strategy = STRATEGY.validate_python({"id": strategy_id, "params": params})
    buy, fill, sell, liquidation = events(run_case(scenario(bars, period), strategy))
    assert (buy.kind, buy.side, buy.price) == ("submit", "BUY", entry)
    assert (sell.kind, sell.side, sell.price) == ("submit", "SELL", exit)
    assert (fill.order_id, liquidation.order_id) == (buy.order_id, sell.order_id)
    assert fill.price == pytest.approx(closes[closes.index(entry) + 1] * 1.0002)
    next_open = bars[closes.index(exit) + 1][0]
    assert liquidation.price == pytest.approx(next_open * 0.9998)


@pytest.mark.parametrize("period", ["1d", "5m"])
def test_dca_accumulates_cost_basis_and_liquidates_on_stop(
    period: Period,
    run_case: Callable[..., RawResult],
) -> None:
    market = scenario(
        [candle(100), candle(100), candle(101), candle(100), candle(85)], period
    )
    strategy = STRATEGY.validate_python(
        {
            "id": "dca",
            "params": {"interval_bars": 2, "amount": 250, "stop_loss_pct": 10},
        }
    )
    result = run_case(market, strategy, capital=1000, slip=0)
    first, second, stop = (event for event in events(result) if event.kind == "fill")
    assert [first.quantity, second.quantity, stop.quantity] == [2, 2, 4]
    assert stop.reason_code == "STOP_GAP"
    assert stop.realized_pnl == pytest.approx(4 * 85 * 0.9999 - 4 * 100 * 1.0001)
    assert result.days[-1].bars[-1].position == 0


@pytest.mark.parametrize(
    ("strategy_id", "params"),
    [
        ("rsi_reversion", {"oversold": 80, "overbought": 20}),
        ("rsi_reversion", {"period": 1}),
        ("bollinger", {"deviations": 0.05}),
        ("breakout", {"period": "20"}),
        ("dca", {"interval_bars": 0}),
        ("dca", {"amount": -1}),
    ],
)
def test_builtin_rejects_invalid_params(
    strategy_id: str, params: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        STRATEGY.validate_python({"id": strategy_id, "params": params})


def test_catalog_and_discriminator_share_registered_strategies() -> None:
    definitions = strategy_catalog()
    assert [definition.id for definition in definitions] == TypeAdapter(
        StrategyId
    ).json_schema()["enum"]
    for definition in definitions:
        params = definition.default_params or {
            param.key: param.default for param in definition.params
        }
        config = STRATEGY.validate_python({"id": definition.id, "params": params})
        assert config.params.model_dump() == params
