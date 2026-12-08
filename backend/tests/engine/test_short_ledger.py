import pytest

from backtest.engine.base import BacktestError, Side
from backtest.engine.execution import Execution, Ledger


def fill(ledger: Ledger, side: Side, quantity: int, price: float):
    return ledger.fill(
        ledger.order(side, price, quantity, 0), 0, price, "NEXT_OPEN_FILL", ""
    )


def test_average_cost_of_longs_through_partial_close_and_full_close() -> None:
    ledger = Ledger(Execution(0.01, 0), 10_000)
    assert fill(ledger, "BUY", 10, 100).realized_pnl is None
    assert fill(ledger, "BUY", 10, 120).realized_pnl is None
    assert (ledger.position, ledger.entry_price, ledger.cost_basis) == (20, 110, 2222)

    partial = fill(ledger, "SELL", 5, 130)
    assert partial.realized_pnl == pytest.approx(5 * 130 * 0.99 - 2222 / 4)
    assert ledger.position == 15
    assert ledger.entry_price == 110
    assert ledger.cost_basis == pytest.approx(2222 * 0.75)

    final = fill(ledger, "SELL", 15, 115)
    assert final.realized_pnl == pytest.approx(15 * 115 * 0.99 - 2222 * 0.75)
    assert (ledger.position, ledger.entry_price, ledger.cost_basis) == (0, 0, 0)
    assert ledger.cash - 10_000 == pytest.approx(
        (partial.realized_pnl or 0) + (final.realized_pnl or 0)
    )


def test_average_proceeds_of_shorts_through_partial_cover_and_full_cover() -> None:
    ledger = Ledger(Execution(0.01, 0), 10_000)
    assert fill(ledger, "SELL", 10, 100).realized_pnl is None
    assert fill(ledger, "SELL", 10, 120).realized_pnl is None
    assert (ledger.position, ledger.entry_price, ledger.cost_basis) == (-20, 110, 2178)
    assert ledger.cash == 12_178

    cover = fill(ledger, "BUY", 5, 95)
    assert cover.realized_pnl == pytest.approx(2178 / 4 - 5 * 95 * 1.01)
    assert ledger.position == -15
    assert ledger.entry_price == 110
    assert ledger.cost_basis == pytest.approx(2178 * 0.75)

    final = fill(ledger, "BUY", 15, 120)
    assert final.realized_pnl == pytest.approx(2178 * 0.75 - 15 * 120 * 1.01)
    assert (ledger.position, ledger.entry_price, ledger.cost_basis) == (0, 0, 0)
    assert ledger.cash - 10_000 == pytest.approx(
        (cover.realized_pnl or 0) + (final.realized_pnl or 0)
    )


def test_reversals_split_the_commission_between_closing_and_opening() -> None:
    ledger = Ledger(Execution(0.01, 0), 10_000)
    fill(ledger, "BUY", 4, 100)
    short = fill(ledger, "SELL", 10, 110)
    assert short.fee == 11
    assert short.realized_pnl == pytest.approx(4 * 110 * 0.99 - 404)
    assert (ledger.position, ledger.entry_price) == (-6, 110)
    assert ledger.cost_basis == pytest.approx(6 * 110 * 0.99)

    long = fill(ledger, "BUY", 9, 90)
    assert long.realized_pnl == pytest.approx(6 * 110 * 0.99 - 6 * 90 * 1.01)
    assert (ledger.position, ledger.entry_price) == (3, 90)
    assert ledger.cost_basis == pytest.approx(3 * 90 * 1.01)
    assert ledger.equity(90) - 10_000 == pytest.approx(
        (short.realized_pnl or 0) + (long.realized_pnl or 0) - 2.7
    )


@pytest.mark.parametrize(("rate", "shares"), [(50, 19), (100, 9), (200, 4)])
def test_short_sizing_excludes_proceeds_from_buying_power(
    rate: float, shares: int
) -> None:
    ledger = Ledger(Execution(0.01, 0), 1000, initial_margin_pct=rate)
    with pytest.raises(BacktestError, match="初始保证金"):
        fill(ledger, "SELL", shares + 1, 100)
    assert (ledger.cash, ledger.position, ledger.entry_price, ledger.cost_basis) == (
        1000,
        0,
        0,
        0,
    )
    fill(ledger, "SELL", shares, 100)
    with pytest.raises(BacktestError, match="初始保证金"):
        fill(ledger, "SELL", 1, 100)
    assert ledger.position == -shares

    # Buy-to-cover remains possible when a price gap has made equity negative.
    fill(ledger, "BUY", shares, 500)
    assert ledger.position == 0
    assert ledger.cash < 0


def test_borrow_charges_net_short_close_value_per_observed_session() -> None:
    ledger = Ledger(Execution(0, 0), 10_000, borrow_fee_apr=36.5)
    assert ledger.accrue_borrow_fee(100) == 0
    fill(ledger, "SELL", 20, 100)
    assert ledger.accrue_borrow_fee(110) == pytest.approx(2.2)
    fill(ledger, "BUY", 10, 105)
    assert ledger.accrue_borrow_fee(105) == pytest.approx(1.05)
    fill(ledger, "BUY", 10, 105)
    assert ledger.accrue_borrow_fee(105) == 0
    assert ledger.borrow_fees == pytest.approx(3.25)
    assert ledger.cash == pytest.approx(9896.75)


def test_short_benchmark_uses_net_opening_sale_proceeds() -> None:
    execution = Execution(0.01, 0.02)
    benchmark = execution.benchmark(100, 2000, -10)
    assert benchmark.position == -10
    assert benchmark.price == 98
    assert benchmark.cost == pytest.approx(-970.2)
    assert benchmark.pnl(90) == pytest.approx(70.2)
    with pytest.raises(BacktestError, match="初始保证金"):
        execution.benchmark(100, 500, -10)
