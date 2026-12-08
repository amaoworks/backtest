import json
import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta
from hashlib import sha256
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
from backtest.db.migrate import upgrade_database
from backtest.db.session import make_engine
from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.engine.service import run_backtest
from backtest.results.builder import ResultContext, result_json
from backtest.strategies.schemas import BuyHold, IntradayT, RunConfig

ET = ZoneInfo("America/New_York")
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "futu" / "spy_5m_page.json"
WEBAPI_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "futu"
    / "spy_5m_webapi_page.json"
)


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


def test_cache_refills_an_incomplete_intraday_session(tmp_path: Path) -> None:
    day = date(2024, 1, 2)
    rows = {day: _intraday_rows(day, drop={"09:35"})}
    client = TableClient(rows)
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine).begin() as session:
        store = CoverageStore(session)

        def load() -> tuple[Bar, ...]:
            return load_bars(
                root=tmp_path,
                store=store,
                history_rows=client.history_rows,
                symbol="US.SPY",
                period="5m",
                adjustment="none",
                start=day,
                end=day,
                now=datetime(2024, 1, 18, 18, tzinfo=ET),
                time_semantics="bar_start",
                namespace="policy-a",
            )

        assert len(load()) == 77
        rows[day] = _intraday_rows(day)[:1]
        recovered = load()
        assert tuple(bar.time_label for bar in recovered) == expected_labels(day, "5m")
        assert load() == recovered
        assert client.calls == [(day, day), (day, day)]


def test_cache_does_not_share_coverage_between_source_policies(tmp_path: Path) -> None:
    day = date(2024, 1, 2)
    first = TableClient({day: _daily_rows([day])})
    second = TableClient({})
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine).begin() as session:
        store = CoverageStore(session)

        def load(client: TableClient, namespace: str) -> tuple[Bar, ...]:
            return load_bars(
                root=tmp_path,
                store=store,
                history_rows=client.history_rows,
                symbol="US.SPY",
                period="1d",
                adjustment="none",
                start=day,
                end=day,
                now=datetime(2024, 1, 18, 18, tzinfo=ET),
                time_semantics="bar_start",
                namespace=namespace,
            )

        previous = load(first, "policy-a")
        assert len(previous) == 1
        assert load(second, "policy-b") == ()
        first.rows.clear()
        assert load(first, "policy-a") == previous
        assert first.calls == [(day, day)]
        second.rows[day] = _daily_rows([day], 101)
        assert load(second, "policy-b")[0].close == 101
        assert load(first, "policy-a")[0].close == 100


def test_cache_namespace_migration_keeps_legacy_futu_coverage(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);
            INSERT INTO alembic_version VALUES ('0005_quote_sources');
            CREATE TABLE coverage_segments (
                symbol VARCHAR NOT NULL,
                period VARCHAR NOT NULL,
                adjustment VARCHAR NOT NULL,
                generation INTEGER NOT NULL,
                start_date DATE NOT NULL,
                end_date DATE NOT NULL,
                fetched_at DATETIME NOT NULL,
                PRIMARY KEY (symbol, period, adjustment, generation, start_date)
            );
            INSERT INTO coverage_segments VALUES (
                'US.SPY', '1d', 'none', 2, '2024-01-02', '2024-01-03', '2024-01-04'
            );
            """
        )
    url = f"sqlite:///{path}"
    upgrade_database(url)
    engine = make_engine(url)
    with sessionmaker(bind=engine).begin() as session:
        store = CoverageStore(session)
        span = (date(2024, 1, 2), date(2024, 1, 3))
        assert store.generation("US.SPY", "1d", "none") == 2
        assert store.ranges("US.SPY", "1d", "none", 2) == [span]
        assert store.generation("US.SPY", "1d", "none", namespace="policy-b") == 0
        store.replace(
            "US.SPY",
            "1d",
            "none",
            2,
            [span],
            datetime(2024, 1, 4),
            namespace="policy-b",
        )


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


def test_snapshot_distinguishes_missing_and_zero_volume_from_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = date(2024, 1, 2)
    base = _bars(_daily_rows([day], 50))[0]
    zero = Snapshot("US.SPY", "1d", "none", "futu", (replace(base, volume=0.0),))
    missing = replace(zero, bars=(replace(base, volume=None),))
    legacy_digest = sha256(
        f"US.SPY|1d|none|RTH\n{base.ts_close}|{base.open:.6f}|{base.high:.6f}|"
        f"{base.low:.6f}|{base.close:.6f}|\n".encode()
    ).hexdigest()
    zero_digest = store_snapshot(tmp_path, zero)
    snapshots = tmp_path / "snapshots"
    legacy_dir = snapshots / legacy_digest[:2]
    legacy_dir.mkdir(exist_ok=True)
    for suffix in (".parquet", ".json"):
        (snapshots / zero_digest[:2] / f"{zero_digest}{suffix}").rename(
            legacy_dir / f"{legacy_digest}{suffix}"
        )

    missing_digest = store_snapshot(tmp_path, missing)
    assert store_snapshot(tmp_path, zero) == zero_digest
    assert len({legacy_digest, zero_digest, missing_digest}) == 3
    assert load_snapshot(tmp_path, missing_digest).bars == missing.bars
    assert load_snapshot(tmp_path, zero_digest).bars == zero.bars
    legacy = load_snapshot(tmp_path, legacy_digest)
    assert legacy.bars == zero.bars

    monkeypatch.setenv("ENGINE", "reference")
    config = RunConfig(start=day, end=day, capital=1000, strategy=BuyHold())
    context = ResultContext(
        "rerun", "0.2.0", datetime(2026, 1, 1, tzinfo=ET), legacy_digest
    )
    result = run_backtest(legacy, config, context)
    assert result["meta"]["data"]["snapshotHash"] == legacy_digest
    assert result["meta"]["data"]["marketHash"] == zero_digest


def test_snapshot_distinguishes_prices_below_six_decimal_places(tmp_path: Path) -> None:
    day = date(2024, 1, 2)
    bars = _bars(_daily_rows([day], 50))
    first = Snapshot("US.SPY", "1d", "none", "futu", bars)
    second = replace(first, bars=(replace(bars[0], close=50.0000001),))
    first_digest = store_snapshot(tmp_path, first)
    second_digest = store_snapshot(tmp_path, second)
    assert first_digest != second_digest
    assert load_snapshot(tmp_path, second_digest).bars == second.bars


def test_futu_client_pages_quota_and_rate_limit() -> None:
    import base64
    from urllib.parse import urlsplit

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from backtest.data.futu_client import HttpResult

    clock = Clock()
    bucket = TokenBucket(50, 30, monotonic=clock.monotonic, sleep=clock.sleep)
    for _ in range(50):
        bucket.acquire()
    assert clock.slept == []
    bucket.acquire()
    assert clock.slept and clock.slept[0] == pytest.approx(30)

    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    first = int(datetime(2024, 1, 2, 9, 30, tzinfo=ET).timestamp() * 1000)
    second = int(datetime(2024, 1, 2, 9, 35, tzinfo=ET).timestamp() * 1000)
    listing_ms = int(datetime(1993, 1, 29, tzinfo=ET).timestamp() * 1000)

    def bar(millis: int, volume: int = 20) -> dict[str, object]:
        return {
            "time_key": millis,
            "date": 20240102,
            "open": 100,
            "high": 100.4,
            "low": 99.6,
            "close": 100,
            "volume": volume,
        }

    responses: list[dict[str, object]] = [
        {
            "ret_code": 0,
            "data": {
                "kline_list": [bar(first)],
                "volume_precision": 0,
                "next_time": first - 1000,
            },
            "pagination": {"has_more": True, "next_page_token": "aabb"},
        },
        {
            "ret_code": 0,
            "data": {"kline_list": [bar(second, 250)], "volume_precision": 2},
            "pagination": {"has_more": False},
        },
        {"ret_code": 0, "data": {"used": 7, "remaining": 0}},
        {"ret_code": 0, "data": {"used": 7, "remaining": 0}},
        {
            "ret_code": 0,
            "data": {
                "basic_list": [
                    {
                        "code": "US.SPY",
                        "name": "SPDR",
                        "stock_type": "ETF",
                        "listing_date": listing_ms,
                    }
                ]
            },
        },
        {
            "ret_code": 0,
            "data": {
                "basic_list": [
                    {
                        "code": "US.SPY",
                        "name": "SPDR",
                        "stock_type": "ETF",
                        "listing_date": listing_ms,
                    }
                ]
            },
        },
    ]
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def sender(
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
    ) -> HttpResult:
        calls.append((method, url, dict(headers), body))
        return HttpResult(200, {}, responses[len(calls) - 1])

    client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=sender,  # type: ignore[arg-type]
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        sync_clock=False,
        rate_limit=50,
    )
    rows = client.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "5m", "qfq"
    )
    assert [row["time_key"] for row in rows] == [
        "2024-01-02 09:30:00",
        "2024-01-02 09:35:00",
    ]
    assert rows[1]["volume"] == 2.5
    first_url = urlsplit(calls[0][1])
    assert first_url.path == "/api/v1.0/quote/US.SPY/history-kline"
    assert "ktype=6" in first_url.query
    assert "autype=1" in first_url.query
    assert "extended_time=0" in first_url.query
    assert "end=2024-01-03" in first_url.query
    assert "page_token=aabb" in calls[1][1]
    assert "end=" not in urlsplit(calls[1][1]).query
    signed = calls[0][2]
    message = "\n".join(
        (signed["X-Timestamp"], "GET", first_url.path, first_url.query, "")
    ).encode()
    key.public_key().verify(base64.b64decode(signed["Authorization"]), message)
    assert signed["X-Api-Key"] == "app-key"
    client.ensure_quota("US.QQQ", {"US.QQQ"})
    with pytest.raises(DataError) as quota:
        client.ensure_quota("US.SPY", set())
    assert quota.value.code == "FUTU_QUOTA_EXCEEDED"
    info = client.symbol("US.SPY")
    assert info.name == "SPDR"
    assert info.listing_date == "1993-01-29"
    assert client.symbol("US.SPY").name == "SPDR"
    assert len(calls) == 5
    clock.now += 301
    assert client.symbol("US.SPY").name == "SPDR"
    assert len(calls) == 6

    daily_calls: list[str] = []

    def daily_sender(
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
    ) -> HttpResult:
        del method, headers, body
        daily_calls.append(url)
        return HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {
                    "kline_list": [bar(first)],
                    "volume_precision": 0,
                },
                "pagination": {"has_more": False},
            },
        )

    daily = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=daily_sender,  # type: ignore[arg-type]
        sleep=clock.sleep,
        sync_clock=False,
        rate_limit=50,
    )
    daily_rows = daily.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "1d", "none"
    )
    assert daily_rows[0]["time_key"] == "2024-01-02 00:00:00"
    assert "end=2024-01-02" in daily_calls[0]
    assert "ktype=2" in daily_calls[0]
    assert "autype=0" in daily_calls[0]

    def denied(
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
    ) -> HttpResult:
        del method, url, headers, body
        return HttpResult(
            200,
            {},
            {
                "ret_code": -9,
                "ret_msg": "没有权限查看行情",
                "error": {"code": "permission_denied"},
            },
        )

    denied_client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=denied,  # type: ignore[arg-type]
        sleep=clock.sleep,
        sync_clock=False,
    )
    with pytest.raises(DataError) as permission:
        denied_client.history_rows(
            "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "1d", "none"
        )
    assert permission.value.code == "FUTU_PERMISSION_DENIED"

    failures = {"count": 0}

    def down(
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
    ) -> HttpResult:
        del method, url, headers, body
        failures["count"] += 1
        raise ConnectionError("webapi refused")

    down_client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=down,  # type: ignore[arg-type]
        sleep=lambda _seconds: None,
        sync_clock=False,
    )
    with pytest.raises(DataError) as unavailable:
        down_client.history_rows(
            "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "1d", "none"
        )
    assert unavailable.value.code == "DATA_SOURCE_UNAVAILABLE"
    assert failures["count"] == 3


def test_webapi_fixture_flows_through_client_and_normalizer() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from backtest.data.futu_client import HttpResult

    raw = json.loads(WEBAPI_FIXTURE.read_text(encoding="utf-8"))
    pem = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )

    def sender(
        _method: str, _url: str, _headers: dict[str, str], _body: bytes | None
    ) -> HttpResult:
        return HttpResult(200, {}, raw)

    client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=sender,  # type: ignore[arg-type]
        sync_clock=False,
    )
    rows = client.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "5m", "qfq"
    )
    bars = normalize_futu_rows(
        rows,
        symbol="US.SPY",
        period="5m",
        adjustment="qfq",
        time_semantics="bar_start",
    )
    assert [bar.time_label for bar in bars] == ["09:35", "09:40", "20:05"]
    assert bars[0].close_time_et().endswith("-05:00")


def test_futu_client_rsa_key_file_and_escaped_pem(tmp_path: Path) -> None:
    import base64
    import hashlib
    from urllib.parse import urlsplit

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    from backtest.data.futu_client import HttpResult

    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = rsa_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    key_file = tmp_path / "futu_rsa.pem"
    key_file.write_text(pem, encoding="utf-8")

    seen: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def sender(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResult:
        seen.append((method, url, dict(headers), body))
        return HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {
                    "basic_list": [
                        {
                            "code": "US.NVDA",
                            "name": "NVIDIA",
                            "stock_type": "STOCK",
                            "listing_date": 917010000000,
                        }
                    ]
                },
            },
        )

    unconfigured = FutuQuoteClient(api_key="", private_key_pem="")
    assert not unconfigured.configured

    file_client = FutuQuoteClient(
        api_key="rsa-app",
        private_key_file=str(key_file),
        sign_alg="RSA-SHA256",
        sender=sender,  # type: ignore[arg-type]
        sync_clock=False,
    )
    assert file_client.configured
    info = file_client.symbol("US.NVDA")
    assert info.name == "NVIDIA"
    assert info.stock_type == "STOCK"
    method, url, headers, body = seen[0]
    assert method == "POST" and body is not None
    parsed = urlsplit(url)
    body_hash = hashlib.sha256(body).hexdigest()
    message = "\n".join(
        (headers["X-Timestamp"], method, parsed.path, parsed.query, body_hash)
    ).encode()
    rsa_key.public_key().verify(
        base64.b64decode(headers["Authorization"]),
        message,
        padding.PKCS1v15(),
        hashes.SHA256(),
    )

    escaped_pem = pem.strip().replace("\n", "\\n")
    escaped_client = FutuQuoteClient(
        api_key="rsa-app",
        private_key_pem=escaped_pem,
        sign_alg="RSA-SHA256",
        sender=sender,  # type: ignore[arg-type]
        sync_clock=False,
    )
    assert escaped_client.symbol("US.NVDA").code == "US.NVDA"

    mismatched = FutuQuoteClient(
        api_key="rsa-app",
        private_key_pem=pem,
        sign_alg="Ed25519",
        sender=sender,  # type: ignore[arg-type]
        sync_clock=False,
    )
    with pytest.raises(DataError, match="签名算法与私钥类型不一致"):
        mismatched.symbol("US.NVDA")


def test_futu_client_clock_sync_auth_error_and_retry_modes() -> None:
    from urllib.parse import urlsplit

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from backtest.data.futu_client import HttpResult

    pem = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )

    # 1. Server-time sync + -12006 resync recovers on retry
    now_s = 1_700_000_000.0
    server_times = [1_700_000_000_000, 1_700_000_010_000]
    quota_attempts = 0
    timestamps: list[str] = []

    def clock_sender(
        _method: str, url: str, headers: dict[str, str], _body: bytes | None
    ) -> HttpResult:
        nonlocal quota_attempts
        path = urlsplit(url).path
        if path == "/api/v1.0/server-time":
            return HttpResult(200, {}, {"server_time_ms": str(server_times.pop(0))})
        timestamps.append(headers["X-Timestamp"])
        quota_attempts += 1
        if quota_attempts == 1:
            return HttpResult(401, {}, {"ret_code": -12006, "ret_msg": "时间戳过期"})
        return HttpResult(200, {}, {"ret_code": 0, "data": {"used": 2, "remaining": 8}})

    clock_client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=clock_sender,  # type: ignore[arg-type]
        clock=lambda: now_s,
        sleep=lambda _s: None,
        sync_clock=True,
    )
    quota = clock_client.quota()
    assert quota.used == 2 and quota.remaining == 8
    assert timestamps == ["1700000000000", "1700000010000"]

    # 2. Genuine 401 auth failure resyncs at most once and surfaces auth error
    auth_calls = 0

    def bad_auth_sender(
        _method: str, url: str, _headers: dict[str, str], _body: bytes | None
    ) -> HttpResult:
        nonlocal auth_calls
        if urlsplit(url).path == "/api/v1.0/server-time":
            return HttpResult(200, {}, {"server_time_ms": "1700000000000"})
        auth_calls += 1
        return HttpResult(401, {}, {"ret_code": 401, "ret_msg": "鉴权失败"})

    bad_auth_client = FutuQuoteClient(
        api_key="bad-key",
        private_key_pem=pem,
        sender=bad_auth_sender,  # type: ignore[arg-type]
        clock=lambda: now_s,
        sleep=lambda _s: None,
        sync_clock=True,
    )
    with pytest.raises(DataError, match="富途 WebAPI 鉴权失败"):
        bad_auth_client.quota()
    assert auth_calls == 2

    # 3. Transient 503 + 429 Retry-After retry and next_time cursor pagination
    slept: list[float] = []
    first_ms = int(datetime(2024, 1, 2, 9, 30, tzinfo=ET).timestamp() * 1000)
    second_ms = int(datetime(2024, 1, 2, 9, 35, tzinfo=ET).timestamp() * 1000)
    seq = [
        HttpResult(503, {}, {"ret_msg": "upstream unavailable"}),
        HttpResult(429, {"retry-after": "2.5"}, {"ret_msg": "too many requests"}),
        HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {
                    "kline_list": [
                        {
                            "time_key": second_ms,
                            "date": 20240102,
                            "open": 100,
                            "high": 101,
                            "low": 99,
                            "close": 100.5,
                            "volume": 10,
                        }
                    ],
                    "volume_precision": 0,
                    "next_time": first_ms,
                },
                "pagination": {"has_more": True},
            },
        ),
        HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {
                    "kline_list": [
                        {
                            "time_key": first_ms,
                            "date": 20240102,
                            "open": 99,
                            "high": 100,
                            "low": 98,
                            "close": 99.5,
                            "volume": 12,
                        }
                    ],
                    "volume_precision": 0,
                },
                "pagination": {"has_more": False},
            },
        ),
    ]
    urls: list[str] = []

    def retry_sender(
        _method: str, url: str, _headers: dict[str, str], _body: bytes | None
    ) -> HttpResult:
        urls.append(url)
        return seq.pop(0)

    retry_client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=retry_sender,  # type: ignore[arg-type]
        sleep=slept.append,
        sync_clock=False,
    )
    rows = retry_client.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 2), "5m", "qfq"
    )
    assert slept == [1.0, 2.5]
    assert [row["time_key"] for row in rows] == [
        "2024-01-02 09:30:00",
        "2024-01-02 09:35:00",
    ]
    assert f"next_time={first_ms}" in urls[-1]
    retry_client.close()


def test_futu_history_continues_after_a_capped_page_without_cursor() -> None:
    from urllib.parse import parse_qs, urlsplit

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from backtest.data.futu_client import HttpResult

    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    calls: list[str] = []

    def minute_bars(day: date, limit: int | None = None) -> list[dict[str, object]]:
        cursor = datetime.combine(day, datetime.min.time(), ET).replace(
            hour=9, minute=35
        )
        close = cursor.replace(hour=16, minute=0)
        rows: list[dict[str, object]] = []
        while cursor <= close:
            rows.append(
                {
                    "time_key": int(cursor.timestamp() * 1000),
                    "date": int(day.strftime("%Y%m%d")),
                    "open": 100,
                    "high": 101,
                    "low": 99,
                    "close": 100,
                    "volume": 10,
                }
            )
            cursor += timedelta(minutes=5)
            if limit is not None and len(rows) >= limit:
                break
        return rows

    def sender(
        _method: str, url: str, _headers: dict[str, str], _body: bytes | None
    ) -> HttpResult:
        query = parse_qs(urlsplit(url).query)
        start = date.fromisoformat(query["start"][0])
        calls.append(start.isoformat())
        if start == date(2024, 1, 2):
            listed = minute_bars(date(2024, 1, 2)) + minute_bars(date(2024, 1, 3), 10)
        elif start == date(2024, 1, 3):
            listed = minute_bars(date(2024, 1, 3))
        else:
            listed = []
        return HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {"kline_list": listed, "volume_precision": 0},
                "pagination": {"has_more": False},
            },
        )

    client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=sender,  # type: ignore[arg-type]
        sync_clock=False,
    )
    rows = client.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 3), "5m", "qfq"
    )
    assert calls == ["2024-01-02", "2024-01-03"]
    assert rows[0]["time_key"] == "2024-01-02 09:35:00"
    assert rows[-1]["time_key"] == "2024-01-03 16:00:00"
    assert len(rows) == 78 * 2

    daily_calls: list[str] = []

    def daily_sender(
        _method: str, url: str, _headers: dict[str, str], _body: bytes | None
    ) -> HttpResult:
        query = parse_qs(urlsplit(url).query)
        start = date.fromisoformat(query["start"][0])
        daily_calls.append(start.isoformat())
        if start > date(2024, 1, 3):
            listed = []
        else:
            listed = [
                {
                    "time_key": int(
                        datetime.combine(start, datetime.min.time(), ET).timestamp()
                        * 1000
                    ),
                    "date": int(start.strftime("%Y%m%d")),
                    "open": 1,
                    "high": 1,
                    "low": 1,
                    "close": 1,
                    "volume": 1,
                }
            ]
        return HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {"kline_list": listed, "volume_precision": 0},
                "pagination": {"has_more": False},
            },
        )

    daily = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=daily_sender,  # type: ignore[arg-type]
        sync_clock=False,
    )
    daily_rows = daily.history_rows(
        "US.SPY", date(2024, 1, 2), date(2024, 1, 5), "1d", "none"
    )
    assert [row["time_key"][:10] for row in daily_rows] == [
        "2024-01-02",
        "2024-01-03",
    ]
    assert daily_calls == ["2024-01-02", "2024-01-03", "2024-01-04"]
    client.close()
    daily.close()


def test_migration_marks_webapi_time_key_as_bar_end(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config

    url = f"sqlite:///{tmp_path / 'app.db'}"
    config = Config()
    config.set_main_option(
        "script_location",
        str(
            Path(__file__).resolve().parents[2]
            / "src"
            / "backtest"
            / "db"
            / "migrations"
        ),
    )
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0007_strategy_plaza")
    with sqlite3.connect(tmp_path / "app.db") as conn:
        conn.execute(
            """
            INSERT INTO futu_settings (
                id, api_base, api_key, sign_alg, rate_limit_per_30s,
                time_key_semantics, version, updated_at
            ) VALUES (
                1, 'https://webapi.futunn.com', 'key', 'Ed25519', 40,
                'bar_start', 3, '2026-05-01 00:00:00'
            )
            """
        )
    command.upgrade(config, "head")
    with sqlite3.connect(tmp_path / "app.db") as conn:
        row = conn.execute(
            "SELECT time_key_semantics, version FROM futu_settings WHERE id = 1"
        ).fetchone()
    assert row == ("bar_end", 4)


def test_futu_client_concurrent_calls_are_thread_safe() -> None:
    from concurrent.futures import ThreadPoolExecutor

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from backtest.data.futu_client import HttpResult

    pem = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )

    def sender(
        _method: str, _url: str, _headers: dict[str, str], body: bytes | None
    ) -> HttpResult:
        code = json.loads((body or b"{}").decode())["code_list"][0]
        return HttpResult(
            200,
            {},
            {
                "ret_code": 0,
                "data": {
                    "basic_list": [
                        {
                            "code": code,
                            "name": f"Name-{code}",
                            "stock_type": "STOCK",
                            "listing_date": 917010000000,
                        }
                    ]
                },
            },
        )

    client = FutuQuoteClient(
        api_key="app-key",
        private_key_pem=pem,
        sender=sender,  # type: ignore[arg-type]
        sync_clock=False,
        rate_limit=100,
    )
    codes = [f"US.SYM{i}" for i in range(16)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(client.symbol, codes))
    assert [item.code for item in results] == codes
    client.close()
