import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import sessionmaker

from backtest.data.cache import load_bars
from backtest.data.calendar import expected_labels, sessions_between
from backtest.data.csv_import import parse_csv
from backtest.data.errors import DataError
from backtest.data.futu_client import FutuQuoteClient, Quota, SymbolInfo, TokenBucket
from backtest.data.normalize import normalize_futu_rows
from backtest.data.snapshot import Bar, Snapshot
from backtest.data.snapshot_store import load_snapshot, store_snapshot
from backtest.data.validate import prepare_market
from backtest.db.base import Base
from backtest.db.coverage import CoverageStore
from backtest.db.session import make_engine
from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.engine.service import run_backtest
from backtest.results.builder import ResultContext, result_json
from backtest.strategies.schemas import BuyHold, IntradayT, RunConfig

ET = ZoneInfo("America/New_York")
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "futu" / "spy_5m_page.json"


def _row(time_key: str, close: float = 100.0, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "time_key": time_key,
        "open": close,
        "high": close + 0.4,
        "low": close - 0.4,
        "close": close,
        "volume": 20,
    }
    payload.update(overrides)
    return payload


def _start_key(day: date, label: str) -> str:
    hour, minute = (int(part) for part in label.split(":"))
    total = hour * 60 + minute - 5
    return f"{day.isoformat()} {total // 60:02d}:{total % 60:02d}:00"


def _daily_rows(days: list[date], close: float = 100.0) -> list[dict[str, object]]:
    return [_row(day.isoformat(), close) for day in days]


def _intraday_rows(
    day: date, close: float = 100.0, *, drop: set[str] | None = None
) -> list[dict[str, object]]:
    skipped = drop or set()
    return [
        _row(_start_key(day, label), close)
        for label in expected_labels(day, "5m")
        if label not in skipped
    ]


def _bars(rows: list[dict[str, object]], period: str = "1d") -> tuple:
    return normalize_futu_rows(
        rows,
        symbol="US.SPY",
        period=period,  # type: ignore[arg-type]
        adjustment="qfq",
        time_semantics="bar_start",
    )


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class StubContext:
    def __init__(
        self, pages: list[tuple[list[dict[str, object]], bytes | None]]
    ) -> None:
        self.pages = pages
        self.calls: list[bytes | None] = []
        self.closed = 0

    def request_history_kline(
        self,
        code: str,
        start: str | None = None,
        end: str | None = None,
        ktype: object = None,
        autype: object = None,
        max_count: int = 1000,
        page_req_key: bytes | None = None,
        extended_time: bool = False,
    ) -> tuple[int, object, object]:
        del code, start, end, ktype, autype, max_count, extended_time
        self.calls.append(page_req_key)
        rows, key = self.pages[len(self.calls) - 1]
        return 0, rows, key

    def get_history_kl_quota(self, get_detail: bool = False) -> tuple[int, object]:
        del get_detail
        return 0, (7, 0, ["US.QQQ"])

    def get_stock_basicinfo(
        self,
        market: object,
        stock_type: object = None,
        code_list: list[str] | None = None,
    ) -> tuple[int, object]:
        del market, stock_type
        code = "US.SPY" if not code_list else code_list[0]
        if code == "US.MISSING":
            return 0, []
        return 0, [
            {
                "code": code,
                "name": "SPDR",
                "stock_type": "ETF",
                "listing_date": "1993-01-29",
            }
        ]

    def close(self) -> None:
        self.closed += 1


class TableClient:
    def __init__(self, rows: dict[date, list[dict[str, object]]]) -> None:
        self.rows = rows
        self.calls: list[tuple[date, date]] = []

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
        *,
        stop: object = None,
    ) -> list[dict[str, object]]:
        del code, period, adjustment, stop
        self.calls.append((start, end))
        found: list[dict[str, object]] = []
        for day in sessions_between(start, end):
            found.extend(self.rows.get(day, []))
        return found

    def quota(self, *, stop: object = None) -> Quota:
        del stop
        raise NotImplementedError

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: object = None
    ) -> None:
        del code, known_symbols, stop

    def symbol(self, code: str) -> SymbolInfo:
        raise NotImplementedError


def test_recorded_futu_page_normalizes_to_rth_bars() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bars = normalize_futu_rows(
        payload["rows"],
        symbol="US.SPY",
        period="5m",
        adjustment="qfq",
        time_semantics=payload["time_semantics"],
    )
    labels = [bar.time_label for bar in bars]
    assert labels[:2] == ["09:35", "09:40"]
    assert "20:05" in labels
    assert bars[0].close_time_et().endswith("-05:00")
    day = date(2024, 1, 2)
    extended = [
        row for row in payload["rows"] if str(row["time_key"]).endswith("20:00:00")
    ]
    prepared = prepare_market(
        normalize_futu_rows(
            _intraday_rows(day) + extended,
            symbol="US.SPY",
            period="5m",
            adjustment="qfq",
            time_semantics="bar_start",
        ),
        period="5m",
        start=day,
        end=day,
        now=datetime(2024, 1, 3, 17, tzinfo=ET),
    )
    assert all(bar.time_label != "20:05" for bar in prepared.bars)
    assert any("丢弃" in note for note in prepared.warnings)
    assert prepared.bars[0].time_label == "09:35"


def test_section_5_3_rows() -> None:
    now = datetime(2024, 1, 16, 18, tzinfo=ET)
    days = list(sessions_between(date(2024, 1, 2), date(2024, 1, 12)))
    holiday_start, holiday_end = date(2023, 12, 22), date(2023, 12, 26)
    holiday_days = list(sessions_between(holiday_start, holiday_end))
    holiday = prepare_market(
        _bars(_daily_rows(holiday_days)),
        period="1d",
        start=holiday_start,
        end=holiday_end,
        now=now,
    )
    assert [bar.trading_date for bar in holiday.bars] == holiday_days
    assert date(2023, 12, 25) not in {bar.trading_date for bar in holiday.bars}

    early = date(2026, 11, 27)
    early_bars = _bars(_intraday_rows(early), "5m")
    assert len(early_bars) == 42
    early_market = prepare_market(
        early_bars,
        period="5m",
        start=early,
        end=early,
        now=datetime(2026, 11, 30, 18, tzinfo=ET),
    )
    assert len(early_market.bars) == 42
    assert early_market.bars[-1].time_label == "13:00"
    assert not any("提早" in note for note in early_market.warnings)

    missing_day = days[1]
    partial_days = [days[0], days[2]]
    with pytest.raises(DataError) as missing:
        prepare_market(
            _bars(_daily_rows(partial_days)),
            period="1d",
            start=days[0],
            end=days[2],
            now=now,
        )
    assert missing.value.code == "DATA_INSUFFICIENT"
    assert missing_day.isoformat() in str(missing.value)

    window = days[:3]
    small_gap_rows = [
        row
        for day in window
        for row in _intraday_rows(day, drop={"10:00"} if day == window[0] else set())
    ]
    small = prepare_market(
        _bars(small_gap_rows, "5m"),
        period="5m",
        start=window[0],
        end=window[-1],
        now=now,
    )
    assert any("日内缺口" in note for note in small.warnings)
    assert len(small.bars) == 78 * 3 - 1

    large_rows = [
        row
        for day in window
        for row in _intraday_rows(
            day, drop={"10:00", "10:05"} if day == window[0] else set()
        )
    ]
    with pytest.raises(DataError) as large:
        prepare_market(
            _bars(large_rows, "5m"),
            period="5m",
            start=window[0],
            end=window[-1],
            now=now,
        )
    assert large.value.code == "DATA_INSUFFICIENT"
    assert "0.5%" in str(large.value)

    outside = [
        _row(f"{days[0].isoformat()} {label}:00")
        for label in expected_labels(days[0], "5m")
    ]
    outside.append(_row(f"{days[0].isoformat()} 20:00:00"))
    dropped = prepare_market(
        normalize_futu_rows(
            outside,
            symbol="US.SPY",
            period="5m",
            adjustment="qfq",
            time_semantics="bar_end",
        ),
        period="5m",
        start=days[0],
        end=days[0],
        now=now,
    )
    assert len(dropped.bars) == 78
    assert any("丢弃" in note for note in dropped.warnings)

    snapped = prepare_market(
        _bars(_daily_rows([date(2024, 1, 8), date(2024, 1, 9)])),
        period="1d",
        start=date(2024, 1, 6),
        end=date(2024, 1, 9),
        now=now,
    )
    assert snapped.start == date(2024, 1, 8)
    assert any("开始日" in note for note in snapped.warnings)

    weekend = prepare_market(
        _bars(_daily_rows([date(2024, 1, 4), date(2024, 1, 5)])),
        period="1d",
        start=date(2024, 1, 4),
        end=date(2024, 1, 7),
        now=now,
    )
    assert weekend.end == date(2024, 1, 5)
    assert any("结束日" in note and "不是交易日" in note for note in weekend.warnings)

    during = prepare_market(
        _bars(_daily_rows([date(2024, 1, 2)])),
        period="1d",
        start=date(2024, 1, 2),
        end=date(2024, 1, 3),
        now=datetime(2024, 1, 3, 10, tzinfo=ET),
    )
    assert during.end == date(2024, 1, 2)
    assert any("最后完整收盘" in note for note in during.warnings)


def test_csv_rejections_include_row_numbers() -> None:
    good = b"timestamp,open,high,low,close,volume\n2024-01-02 09:30,10,11,9,10.5,5\n"
    imported = parse_csv(
        good,
        symbol="US.SPY",
        timezone="America/New_York",
        time_semantics="bar_start",
        adjustment="unknown",
    )
    assert imported.period == "5m"
    assert imported.bars[0].time_label == "09:35"

    with pytest.raises(DataError) as bad_price:
        parse_csv(
            b"date,open,high,low,close\n2024-01-02,10,9,9,10\n",
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="qfq",
        )
    assert bad_price.value.row == 2
    assert "第 2 行" in str(bad_price.value)

    with pytest.raises(DataError) as duplicate:
        parse_csv(
            b"date,open,high,low,close\n2024-01-02,10,11,9,10\n2024-01-02,10,11,9,10\n",
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="none",
        )
    assert duplicate.value.row == 3

    with pytest.raises(DataError) as off_grid:
        parse_csv(
            b"timestamp,open,high,low,close\n2024-01-02 09:31,10,11,9,10\n",
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="qfq",
        )
    assert off_grid.value.row == 2

    with pytest.raises(DataError) as empty:
        parse_csv(
            b"date,open,high,low,close\n",
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="qfq",
        )
    assert empty.value.code == "VALIDATION_ERROR"

    with pytest.raises(DataError) as huge:
        parse_csv(
            b"x" * (15 * 1024 * 1024 + 1),
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="qfq",
        )
    assert huge.value.code == "FILE_TOO_LARGE"

    header = "date,open,high,low,close\n"
    body = "".join(
        f"{(date(2000, 1, 1) + timedelta(days=index)).isoformat()},10,11,9,10\n"
        for index in range(120_001)
    )
    with pytest.raises(DataError) as too_many:
        parse_csv(
            (header + body).encode(),
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="qfq",
        )
    assert too_many.value.row is not None
    assert "120000" in str(too_many.value)

    sessions = list(sessions_between(date(2018, 1, 2), date(2024, 6, 1)))[:1501]
    wide = "date,open,high,low,close\n" + "".join(
        f"{day.isoformat()},10,11,9,10\n" for day in sessions
    )
    with pytest.raises(DataError) as too_many_days:
        parse_csv(
            wide.encode(),
            symbol="US.SPY",
            timezone="America/New_York",
            time_semantics="bar_end",
            adjustment="qfq",
        )
    assert "1500" in str(too_many_days.value)


def test_dst_offsets_across_the_change_week() -> None:
    bars = normalize_futu_rows(
        [
            _row("2026-03-06 15:55:00"),
            _row("2026-03-09 16:00:00"),
        ],
        symbol="US.SPY",
        period="5m",
        adjustment="none",
        time_semantics="bar_start",
    )
    assert bars[0].close_time_et().endswith("-05:00")
    assert bars[1].time_label == "16:05" or bars[1].close_time_et().endswith("-04:00")
    ends = normalize_futu_rows(
        [_row("2026-03-06 16:00:00"), _row("2026-03-09 16:00:00")],
        symbol="US.SPY",
        period="5m",
        adjustment="none",
        time_semantics="bar_end",
    )
    assert ends[0].close_time_et().endswith("-05:00")
    assert ends[1].close_time_et().endswith("-04:00")
    assert ends[0].time_label == "16:00"
    assert ends[1].time_label == "16:00"


def test_s14_flattens_on_the_early_close_bar() -> None:
    day = date(2026, 11, 27)
    rows = []
    for index, label in enumerate(expected_labels(day, "5m")):
        low = 50 if index == 1 else 99.6
        rows.append(_row(_start_key(day, label), 100, low=low))
    bars = normalize_futu_rows(
        rows, symbol="US.SPY", period="5m", adjustment="qfq", time_semantics="bar_start"
    )
    assert len(bars) == 42
    assert bars[-1].time_label == "13:00"
    snapshot = Snapshot("US.SPY", "5m", "qfq", "futu", bars)
    config = RunConfig(start=day, end=day, capital=25000, strategy=IntradayT())
    for engine in (ReferenceEngine(), NautilusEngine()):
        result = engine.run(snapshot, config)
        events = result.days[0].events
        assert any(
            event.reason_code == "EOD_FLATTEN" and event.bar_index == 41
            for event in events
        )


def test_cache_hit_miss_and_qfq_generation(tmp_path: Path) -> None:
    days = list(sessions_between(date(2024, 1, 2), date(2024, 1, 31)))
    rows = {day: [_row(day.isoformat(), 100)] for day in days}
    client = TableClient(rows)
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    store = CoverageStore(session)
    now = datetime(2024, 1, 18, 18, tzinfo=ET)
    first = days[:5]
    loaded = load_bars(
        root=tmp_path,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period="1d",
        adjustment="qfq",
        start=first[0],
        end=first[-1],
        now=now,
        time_semantics="bar_start",
    )
    assert [bar.trading_date for bar in loaded] == first
    assert client.calls == [(first[0], first[-1])]
    client.calls.clear()
    again = load_bars(
        root=tmp_path,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period="1d",
        adjustment="qfq",
        start=first[0],
        end=first[-1],
        now=now,
        time_semantics="bar_start",
    )
    assert again == loaded
    assert client.calls == []

    extended = days[:8]
    partial = load_bars(
        root=tmp_path,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period="1d",
        adjustment="qfq",
        start=extended[0],
        end=extended[-1],
        now=now,
        time_semantics="bar_start",
    )
    assert [bar.trading_date for bar in partial] == extended
    assert client.calls == [(days[4], extended[-1])]
    assert store.generation("US.SPY", "1d", "qfq") == 1

    rows[days[7]] = [_row(days[7].isoformat(), 101)]
    client.calls.clear()
    load_bars(
        root=tmp_path,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period="1d",
        adjustment="qfq",
        start=days[8],
        end=days[11],
        now=now,
        time_semantics="bar_start",
    )
    assert store.generation("US.SPY", "1d", "qfq") == 2
    assert (
        tmp_path / "cache" / "futu" / "US.SPY" / "1d" / "qfq" / "gen-1" / "2024.parquet"
    ).exists()
    assert (
        tmp_path / "cache" / "futu" / "US.SPY" / "1d" / "qfq" / "gen-2" / "2024.parquet"
    ).exists()
    assert client.calls[-1][0] == days[0]
    client.calls.clear()
    overlap = load_bars(
        root=tmp_path,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period="1d",
        adjustment="qfq",
        start=days[7],
        end=days[7],
        now=now,
        time_semantics="bar_start",
    )
    assert client.calls == []
    assert overlap[0].close == 101
    session.close()


def test_cache_backfills_with_one_adjustment_generation(tmp_path: Path) -> None:
    days = list(sessions_between(date(2024, 1, 2), date(2024, 1, 10)))
    rows = {day: [_row(day.isoformat(), 100)] for day in days}
    client = TableClient(rows)
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine).begin() as session:
        store = CoverageStore(session)

        def load(start: date, end: date) -> tuple[Bar, ...]:
            return load_bars(
                root=tmp_path,
                store=store,
                history_rows=client.history_rows,
                symbol="US.SPY",
                period="1d",
                adjustment="qfq",
                start=start,
                end=end,
                now=datetime(2024, 1, 18, 18, tzinfo=ET),
                time_semantics="bar_start",
            )

        assert len(load(days[2], days[-1])) == len(days) - 2
        rows.update({day: [_row(day.isoformat(), 50)] for day in days})
        client.calls.clear()
        bars = load(days[0], days[3])
        assert [bar.close for bar in bars] == [50] * 4
        assert client.calls == [(days[0], days[2]), (days[0], days[-1])]
        assert store.generation("US.SPY", "1d", "qfq") == 2
        client.calls.clear()
        assert load(days[-1], days[-1])[0].close == 50
        assert client.calls == []


def test_cache_rebuilds_when_only_database_is_restored(tmp_path: Path) -> None:
    day = date(2024, 1, 2)
    client = TableClient({day: [_row(day.isoformat())]})
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    now = datetime(2024, 1, 18, 18, tzinfo=ET)
    with sessionmaker(bind=engine).begin() as session:
        store = CoverageStore(session)
        store.replace("US.SPY", "1d", "qfq", 1, [(day, day)], now)
        for expected_calls in ([(day, day)], []):
            client.calls.clear()
            bars = load_bars(
                root=tmp_path,
                store=store,
                history_rows=client.history_rows,
                symbol="US.SPY",
                period="1d",
                adjustment="qfq",
                start=day,
                end=day,
                now=now,
                time_semantics="bar_start",
            )
            assert [bar.trading_date for bar in bars] == [day]
            assert client.calls == expected_calls


def test_snapshot_hash_keeps_warmup_separate_and_rerun_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    days = list(sessions_between(date(2024, 1, 2), date(2024, 1, 10)))
    bars = _bars(_daily_rows(days, 50))
    snapshot = Snapshot("US.SPY", "1d", "none", "futu", bars)
    digest = store_snapshot(tmp_path, snapshot)
    assert digest == snapshot.content_hash(snapshot.bars)
    market = tuple(bar for bar in bars if bar.trading_date >= days[2])
    assert snapshot.content_hash(market) != digest
    restored = load_snapshot(tmp_path, digest)
    assert restored.content_hash(restored.bars) == digest
    config = RunConfig(start=days[2], end=days[-1], capital=25000, strategy=BuyHold())
    context = ResultContext("job", "0.1.0", datetime(2026, 1, 1, tzinfo=ET))
    for engine_name in ("reference", "nautilus"):
        monkeypatch.setenv("ENGINE", engine_name)
        first = result_json(run_backtest(restored, config, context))
        second = result_json(run_backtest(restored, config, context))
        assert first == second


def test_futu_client_pages_quota_and_rate_limit() -> None:
    clock = Clock()
    bucket = TokenBucket(50, 30, monotonic=clock.monotonic, sleep=clock.sleep)
    for _ in range(50):
        bucket.acquire()
    assert clock.slept == []
    bucket.acquire()
    assert clock.slept and clock.slept[0] == pytest.approx(30)

    stub = StubContext(
        [
            ([_row("2024-01-02 09:30:00")], b"\x00\xffpage-2"),
            ([_row("2024-01-02 09:35:00")], None),
        ]
    )
    client = FutuQuoteClient(
        "127.0.0.1",
        11111,
        context_factory=lambda: stub,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    rows = client.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "5m", "qfq"
    )
    assert [row["time_key"] for row in rows] == [
        "2024-01-02 09:30:00",
        "2024-01-02 09:35:00",
    ]
    assert stub.calls == [None, b"\x00\xffpage-2"]
    client.ensure_quota("US.QQQ", set())
    with pytest.raises(DataError) as quota:
        client.ensure_quota("US.SPY", set())
    assert quota.value.code == "FUTU_QUOTA_EXCEEDED"
    info = client.symbol("US.SPY")
    assert info.name == "SPDR"
    assert info.listing_date == "1993-01-29"

    symbol_calls = {"count": 0}

    class CountingStub(StubContext):
        def get_stock_basicinfo(
            self,
            market: object,
            stock_type: object = None,
            code_list: list[str] | None = None,
        ) -> tuple[int, object]:
            symbol_calls["count"] += 1
            return super().get_stock_basicinfo(market, stock_type, code_list)

    cached_client = FutuQuoteClient(
        "127.0.0.1",
        11111,
        context_factory=lambda: CountingStub([]),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert cached_client.symbol("US.SPY").name == "SPDR"
    assert cached_client.symbol("US.SPY").name == "SPDR"
    assert symbol_calls["count"] == 1
    clock.now += 301
    assert cached_client.symbol("US.SPY").name == "SPDR"
    assert symbol_calls["count"] == 2

    class Denied(StubContext):
        def request_history_kline(
            self, *args: object, **kwargs: object
        ) -> tuple[int, object, object]:
            del args, kwargs
            return -1, "没有权限查看行情", None

    denied = FutuQuoteClient(
        "127.0.0.1", 11111, context_factory=lambda: Denied([]), sleep=clock.sleep
    )
    with pytest.raises(DataError) as permission:
        denied.history_rows("US.SPY", date(2024, 1, 2), date(2024, 1, 2), "1d", "qfq")
    assert permission.value.code == "FUTU_PERMISSION_DENIED"

    failures = {"count": 0}

    def factory() -> StubContext:
        failures["count"] += 1
        raise ConnectionError("opend refused")

    down = FutuQuoteClient(
        "127.0.0.1", 11111, context_factory=factory, sleep=lambda _seconds: None
    )
    with pytest.raises(DataError) as unavailable:
        down.history_rows("US.SPY", date(2024, 1, 2), date(2024, 1, 2), "1d", "none")
    assert unavailable.value.code == "DATA_SOURCE_UNAVAILABLE"
    assert failures["count"] == 3
