import re
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import inspect
from sqlalchemy.orm import Session, sessionmaker

from backtest.api.main import prepare_runtime
from backtest.clock import utcnow
from backtest.config import Settings
from backtest.data.errors import DataError
from backtest.data.futu_client import HttpResult
from backtest.data.massive_client import MassiveQuoteClient
from backtest.data.normalize import normalize_futu_rows
from backtest.data.quote_config import CompositeQuoteClient
from backtest.data.tiingo_client import TiingoQuoteClient
from backtest.db.models import QuotePolicy
from backtest.db.session import make_session_factory, session_scope

ET = ZoneInfo("America/New_York")
DAY = date(2024, 1, 2)
NEXT = date(2024, 1, 3)


def _pem() -> str:
    return (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def _ready(
    tmp_path: Path,
    *,
    massive_api_key: str = "",
    tiingo_api_token: str = "",
    futu_api_key: str = "",
    futu_api_private_key: str = "",
    futu_time_key_semantics: str = "bar_start",
) -> tuple[Settings, sessionmaker[Session]]:
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path / "data",
        session_secret="a" * 32,
        massive_api_key=massive_api_key,
        massive_rate_limit_per_minute=1000,
        tiingo_api_token=tiingo_api_token,
        tiingo_rate_limit_per_hour=10_000,
        futu_api_key=futu_api_key,
        futu_api_private_key=futu_api_private_key,
        futu_time_key_semantics=futu_time_key_semantics,  # type: ignore[arg-type]
    )
    prepare_runtime(settings)
    return settings, make_session_factory(settings.sqlite_url())


def _millis(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _agg(moment: datetime, close: float) -> dict[str, object]:
    return {
        "t": _millis(moment),
        "o": close,
        "h": close,
        "l": close,
        "c": close,
        "v": 10,
    }


def _ok(results: object, nxt: str | None = None) -> HttpResult:
    payload: dict[str, object] = {"status": "OK", "results": results}
    if nxt:
        payload["next_url"] = nxt
    return HttpResult(200, {}, payload)


def _range(url: str) -> tuple[str, date, date]:
    matched = re.search(
        r"/range/\d+/(day|minute)/(\d{4}-\d{2}-\d{2})/(\d{4}-\d{2}-\d{2})",
        url,
    )
    assert matched is not None, url
    return (
        matched.group(1),
        date.fromisoformat(matched.group(2)),
        date.fromisoformat(matched.group(3)),
    )


def test_migration_0005_adds_quote_source_tables(tmp_path: Path) -> None:
    _settings, factory = _ready(tmp_path)
    bind = factory.kw["bind"]
    names = set(inspect(bind).get_table_names())
    assert {"massive_settings", "tiingo_settings", "quote_policy"} <= names
    columns = {column["name"] for column in inspect(bind).get_columns("workers")}
    assert {
        "massive_status",
        "massive_detail",
        "massive_checked_at",
        "tiingo_status",
        "tiingo_detail",
        "tiingo_checked_at",
    } <= columns


def test_massive_daily_timestamps_follow_the_session_they_open() -> None:
    calls: list[str] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        assert headers["Authorization"] == "Bearer massive-key"
        assert "apiKey" not in url
        calls.append(url)
        thursday = date(2024, 1, 4)
        friday = date(2024, 1, 5)
        sunday = date(2024, 1, 7)
        return _ok(
            [
                _agg(
                    datetime(
                        thursday.year, thursday.month, thursday.day, 21, tzinfo=ET
                    ),
                    5,
                ),
                _agg(datetime(sunday.year, sunday.month, sunday.day, 21, tzinfo=ET), 8),
                _agg(datetime(friday.year, friday.month, friday.day, 21, tzinfo=ET), 6),
                _agg(
                    datetime(thursday.year, thursday.month, thursday.day, 0, tzinfo=ET),
                    4,
                ),
                _agg(
                    datetime(
                        thursday.year, thursday.month, thursday.day, 16, tzinfo=ET
                    ),
                    4.5,
                ),
            ]
        )

    client = MassiveQuoteClient(api_key="massive-key", sender=sender)
    rows = client.history_rows(
        "US.BRK.B", date(2024, 1, 4), date(2024, 1, 8), "1d", "none"
    )
    assert len(calls) == 1
    assert "/ticker/BRK.B/" in calls[0]
    assert "adjusted=false" in calls[0]
    keys = [str(row["time_key"]) for row in rows]
    assert keys.count("2024-01-04 00:00:00") == 2
    assert keys.count("2024-01-05 00:00:00") == 1
    assert keys.count("2024-01-08 00:00:00") == 2
    client.close()


def test_massive_five_minute_pages_regular_hours_and_skips_a_closed_month() -> None:
    pages = {"https://api.massive.com/next-page": False}

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        assert headers["Authorization"] == "Bearer massive-key"
        if url in pages:
            return _ok([_agg(datetime(2024, 1, 2, 15, 55, tzinfo=ET), 2)])
        assert "adjusted=false" in url
        return _ok(
            [
                _agg(datetime(2024, 1, 2, 9, 25, tzinfo=ET), 9),
                _agg(datetime(2024, 1, 2, 9, 30, tzinfo=ET), 1),
                _agg(datetime(2024, 1, 2, 16, 0, tzinfo=ET), 3),
            ],
            nxt="/next-page",
        )

    client = MassiveQuoteClient(api_key="massive-key", sender=sender)
    rows = client.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    assert [row["time_key"] for row in rows] == [
        "2024-01-02 09:30:00",
        "2024-01-02 15:55:00",
    ]

    def forbidden(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        _timespan, start, end = _range(url)
        if start.month == 1:
            return HttpResult(403, {}, {"status": "NOT_AUTHORIZED", "error": "plan"})
        assert end.month == 2
        return _ok([_agg(datetime(2024, 2, 1, 9, 30, tzinfo=ET), 6)])

    windowed = MassiveQuoteClient(api_key="massive-key", sender=forbidden)
    kept = windowed.history_rows(
        "US.AAPL", date(2024, 1, 16), date(2024, 2, 2), "5m", "none"
    )
    assert [row["time_key"] for row in kept] == ["2024-02-01 09:30:00"]

    def always_forbidden(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return HttpResult(403, {}, {"status": "NOT_AUTHORIZED"})

    blocked = MassiveQuoteClient(api_key="massive-key", sender=always_forbidden)
    with pytest.raises(DataError) as caught:
        blocked.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    assert caught.value.code == "QUOTE_WINDOW"
    client.close()
    windowed.close()
    blocked.close()


@pytest.mark.parametrize(
    "next_page",
    ["https://other.example/next", "http://api.massive.com/next"],
)
def test_massive_sends_credentials_only_to_the_configured_origin(
    next_page: str,
) -> None:
    calls: list[str] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        calls.append(url)
        return _ok([], nxt=next_page)

    client = MassiveQuoteClient(api_key="mock-key", sender=sender)
    with pytest.raises(DataError, match="分页地址与 API 地址的来源不一致"):
        client.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    assert len(calls) == 1
    client.close()


def test_massive_rejects_qfq_and_does_not_split_an_invalid_key() -> None:
    calls: list[str] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        calls.append(url)
        return HttpResult(401, {}, {"error": "Unknown API Key"})

    client = MassiveQuoteClient(api_key="bad", sender=sender)
    with pytest.raises(DataError, match="不能当作前复权") as rejected:
        client.history_rows("US.AAPL", DAY, NEXT, "1d", "qfq")
    assert rejected.value.code == "DATA_SOURCE_UNAVAILABLE"
    assert calls == []
    with pytest.raises(DataError, match="API Key 无效"):
        client.history_rows("US.AAPL", DAY, NEXT, "1d", "none")
    assert len(calls) == 1
    client.close()


def test_massive_daily_split_keeps_the_half_inside_the_plan_window() -> None:
    calls: list[tuple[date, date]] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        _timespan, start, end = _range(url)
        calls.append((start, end))
        if start < date(2024, 1, 4):
            return HttpResult(403, {}, {"status": "NOT_AUTHORIZED", "error": "window"})
        results = []
        for day, close in ((date(2024, 1, 4), 4.0), (date(2024, 1, 5), 5.0)):
            if start <= day <= end:
                results.append(
                    _agg(datetime(day.year, day.month, day.day, tzinfo=ET), close)
                )
        return _ok(results)

    client = MassiveQuoteClient(api_key="massive-key", sender=sender)
    rows = client.history_rows(
        "US.AAPL", date(2024, 1, 2), date(2024, 1, 5), "1d", "none"
    )
    assert [(start < date(2024, 1, 4)) for start, _end in calls].count(True) >= 1
    assert [row["time_key"] for row in rows] == [
        "2024-01-04 00:00:00",
        "2024-01-05 00:00:00",
    ]
    assert [row["close"] for row in rows] == [4.0, 5.0]
    client.close()


def test_tiingo_daily_keeps_the_calendar_date_and_adjustment_fields() -> None:
    calls: list[tuple[str, str]] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        calls.append((url, headers["Authorization"]))
        return HttpResult(
            200,
            {},
            [
                {
                    "date": "2024-01-02T00:00:00.000Z",
                    "open": 1,
                    "high": 2,
                    "low": 0.5,
                    "close": 1.5,
                    "volume": 10,
                    "adjOpen": 10,
                    "adjHigh": 20,
                    "adjLow": 5,
                    "adjClose": 15,
                    "adjVolume": 100,
                }
            ],
        )

    client = TiingoQuoteClient(api_token="tiingo-token", sender=sender)
    raw = client.history_rows("US.BRK.B", DAY, DAY, "1d", "none")
    adjusted = client.history_rows("US.BRK.B", DAY, DAY, "1d", "qfq")
    assert raw[0]["time_key"] == "2024-01-02 00:00:00"
    assert raw[0]["close"] == 1.5
    assert raw[0]["volume"] == 10
    assert adjusted[0]["close"] == 15
    assert adjusted[0]["volume"] == 100
    assert all("/tiingo/daily/BRK-B/prices" in url for url, _auth in calls)
    assert all(auth == "Token tiingo-token" for _url, auth in calls)
    assert all("token=" not in url.lower() for url, _auth in calls)
    client.close()


def test_tiingo_five_minute_converts_utc_and_rejects_qfq() -> None:
    calls: list[str] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        calls.append(url)
        return HttpResult(
            200,
            {},
            [
                {
                    "date": "2024-01-02T14:25:00Z",
                    "open": 1,
                    "high": 1,
                    "low": 1,
                    "close": 1,
                },
                {
                    "date": "2024-01-02T14:30:00Z",
                    "open": 2,
                    "high": 3,
                    "low": 2,
                    "close": 2.5,
                    "volume": 8,
                },
                {
                    "date": "2024-01-02T21:00:00Z",
                    "open": 9,
                    "high": 9,
                    "low": 9,
                    "close": 9,
                },
            ],
        )

    client = TiingoQuoteClient(api_token="tiingo-token", sender=sender)
    with pytest.raises(DataError, match="5 分钟线没有分红复权"):
        client.history_rows("US.AAPL", DAY, DAY, "5m", "qfq")
    assert calls == []
    rows = client.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    assert calls[0].count("resampleFreq=5min") == 1
    assert "columns=open%2Chigh%2Clow%2Cclose%2Cvolume" in calls[0]
    assert rows == [
        {
            "time_key": "2024-01-02 09:30:00",
            "open": 2,
            "high": 3,
            "low": 2,
            "close": 2.5,
            "volume": 8,
        }
    ]
    client.close()


def test_composite_fills_gaps_and_routes_adjustments(tmp_path: Path) -> None:
    settings, factory = _ready(
        tmp_path, massive_api_key="massive-key", tiingo_api_token="tiingo-token"
    )
    massive_calls: list[str] = []
    tiingo_calls: list[str] = []

    def massive_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        assert headers["Authorization"] == "Bearer massive-key"
        massive_calls.append(url)
        if "/range/1/day/" in url:
            return _ok([_agg(datetime(2024, 1, 2, tzinfo=ET), 3)])
        return _ok(
            [
                _agg(datetime(2024, 1, 2, 9, 30, tzinfo=ET), 11),
                _agg(datetime(2024, 1, 2, 9, 35, tzinfo=ET), 7),
            ]
        )

    def tiingo_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        assert headers["Authorization"] == "Token tiingo-token"
        tiingo_calls.append(url)
        if "/tiingo/daily/" in url:
            return HttpResult(
                200,
                {},
                [
                    {
                        "date": "2024-01-02",
                        "open": 1,
                        "high": 1,
                        "low": 1,
                        "close": 9,
                        "volume": 1,
                        "adjClose": 15,
                        "adjOpen": 15,
                        "adjHigh": 15,
                        "adjLow": 15,
                        "adjVolume": 1,
                    },
                    {
                        "date": "2024-01-03",
                        "open": 4,
                        "high": 4,
                        "low": 4,
                        "close": 4,
                        "volume": 2,
                        "adjClose": 40,
                        "adjOpen": 40,
                        "adjHigh": 40,
                        "adjLow": 40,
                        "adjVolume": 2,
                    },
                ],
            )
        return HttpResult(
            200,
            {},
            [
                {
                    "date": "2024-01-02T14:30:00Z",
                    "open": 22,
                    "high": 22,
                    "low": 22,
                    "close": 22,
                    "volume": 1,
                },
                {
                    "date": "2024-01-02T14:35:00Z",
                    "open": 23,
                    "high": 23,
                    "low": 23,
                    "close": 23,
                    "volume": 1,
                },
            ],
        )

    client = CompositeQuoteClient(
        factory,
        settings,
        massive_sender=massive_sender,
        tiingo_sender=tiingo_sender,
        sync_clock=False,
    )
    daily = client.history_rows("US.AAPL", DAY, NEXT, "1d", "none")
    assert [(row["time_key"], row["close"]) for row in daily] == [
        ("2024-01-02 00:00:00", 3),
        ("2024-01-03 00:00:00", 4),
    ]
    assert any("/range/1/day/" in url for url in massive_calls)
    assert any("startDate=2024-01-03" in url for url in tiingo_calls)

    intraday = client.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    assert [(row["time_key"], row["close"]) for row in intraday] == [
        ("2024-01-02 09:30:00", 11),
        ("2024-01-02 09:35:00", 7),
    ]

    before = len(massive_calls)
    adjusted = client.history_rows("US.AAPL", DAY, DAY, "1d", "qfq")
    assert adjusted[0]["close"] == 15
    assert len(massive_calls) == before
    with pytest.raises(DataError, match="5 分钟前复权只走富途"):
        client.history_rows("US.AAPL", DAY, DAY, "5m", "qfq")
    assert len(massive_calls) == before

    with session_scope(factory) as session:
        session.add(
            QuotePolicy(
                id=1,
                priority="tiingo,massive,futu",
                futu_enabled=0,
                massive_enabled=1,
                tiingo_enabled=1,
                version=1,
                updated_by="test",
                updated_at=utcnow(),
            )
        )
    reversed_rows = client.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    assert [(row["time_key"], row["close"]) for row in reversed_rows] == [
        ("2024-01-02 09:30:00", 22),
        ("2024-01-02 09:35:00", 23),
    ]
    client.close()


def test_composite_reports_a_partial_outage(tmp_path: Path) -> None:
    settings, factory = _ready(
        tmp_path, massive_api_key="massive-key", tiingo_api_token="tiingo-token"
    )

    def massive_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return HttpResult(500, {}, {"error": "boom"})

    def tiingo_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return HttpResult(
            200,
            {},
            [
                {
                    "date": "2024-01-02",
                    "close": 1,
                    "open": 1,
                    "high": 1,
                    "low": 1,
                    "volume": 1,
                }
            ],
        )

    client = CompositeQuoteClient(
        factory,
        settings,
        massive_sender=massive_sender,
        tiingo_sender=tiingo_sender,
        sync_clock=False,
    )
    with pytest.raises(DataError) as caught:
        client.history_rows("US.AAPL", DAY, NEXT, "1d", "none")
    assert caught.value.code == "DATA_INSUFFICIENT"
    assert "2024-01-03" in str(caught.value)
    assert "Massive" in str(caught.value)
    client.close()


def test_composite_shifts_futu_bar_end_and_keeps_daily_dates(tmp_path: Path) -> None:
    settings, factory = _ready(
        tmp_path,
        futu_api_key="futu-key",
        futu_api_private_key=_pem(),
        futu_time_key_semantics="bar_end",
    )
    close_at = datetime(2024, 1, 2, 9, 35, tzinfo=ET)

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        if "ktype=6" in url:
            bar = {
                "time_key": _millis(close_at),
                "open": 1,
                "high": 2,
                "low": 1,
                "close": 1.5,
                "volume": 10,
            }
        else:
            bar = {
                "time_key": 1,
                "date": 20240102,
                "open": 8,
                "high": 8,
                "low": 8,
                "close": 8,
                "volume": 3,
            }
        return HttpResult(
            200,
            {},
            {"ret_code": 0, "data": {"kline_list": [bar], "volume_precision": 0}},
        )

    client = CompositeQuoteClient(
        factory, settings, futu_sender=sender, sync_clock=False
    )
    intraday = client.history_rows("US.AAPL", DAY, DAY, "5m", "none")
    daily = client.history_rows("US.AAPL", DAY, DAY, "1d", "none")
    assert intraday[0]["time_key"] == "2024-01-02 09:30:00"
    bars = normalize_futu_rows(
        intraday,
        symbol="US.AAPL",
        period="5m",
        adjustment="none",
        time_semantics="bar_start",
    )
    assert bars[0].time_label == "09:35"
    assert daily[0]["time_key"] == "2024-01-02 00:00:00"
    assert daily[0]["close"] == 8
    client.close()


def test_composite_namespace_probe_and_symbol(tmp_path: Path) -> None:
    empty_settings, empty_factory = _ready(tmp_path / "empty")
    empty = CompositeQuoteClient(empty_factory, empty_settings, sync_clock=False)
    assert empty.cache_namespace == "futu"
    assert empty.configured is False
    assert empty.config_version() == empty.config_version()

    futu_settings, futu_factory = _ready(
        tmp_path / "futu", futu_api_key="futu-key", futu_api_private_key=_pem()
    )
    futu_only = CompositeQuoteClient(futu_factory, futu_settings, sync_clock=False)
    assert futu_only.cache_namespace == "futu"

    settings, factory = _ready(
        tmp_path / "both",
        massive_api_key="massive-key",
        tiingo_api_token="tiingo-token",
    )

    def massive_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        assert headers["Authorization"] == "Bearer massive-key"
        assert "apiKey" not in url
        return _ok(
            {
                "ticker": "AAPL",
                "name": "Apple",
                "type": "CS",
                "list_date": "1980-12-12",
            }
        )

    def tiingo_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return HttpResult(200, {}, {"message": "You successfully authenticated."})

    client = CompositeQuoteClient(
        factory,
        settings,
        massive_sender=massive_sender,
        tiingo_sender=tiingo_sender,
        sync_clock=False,
    )
    assert client.cache_namespace != "futu"
    assert len(client.cache_namespace) == 16
    quota = client.quota()
    assert (quota.used, quota.remaining) == (0, 0)
    report = client.source_probe()
    assert report["futu"].status == "off"
    assert report["massive"].status == "ok"
    assert report["tiingo"].status == "ok"
    info = client.symbol("US.AAPL")
    assert (info.code, info.name, info.stock_type, info.listing_date) == (
        "US.AAPL",
        "Apple",
        "STOCK",
        "1980-12-12",
    )
    client.ensure_quota("US.AAPL", set())
    empty.close()
    futu_only.close()
    client.close()


def test_vendor_symbol_lookup_rejects_other_asset_types() -> None:
    def massive_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return _ok(
            {"ticker": "SPY", "name": "SPDR", "type": "ETF", "list_date": "1993-01-29"}
        )

    massive = MassiveQuoteClient(api_key="massive-key", sender=massive_sender)
    info = massive.symbol("US.SPY")
    assert info.stock_type == "ETF"
    assert info.code == "US.SPY"

    def crypto(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return _ok({"ticker": "BTC", "name": "Bitcoin", "type": "CRYPTO"})

    rejected = MassiveQuoteClient(api_key="massive-key", sender=crypto)
    with pytest.raises(DataError, match="不是股票或 ETF"):
        rejected.symbol("US.AAPL")

    def tiingo_sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, headers, body
        if url.endswith("/utilities/search/BRK-B"):
            return HttpResult(200, {}, [{"ticker": "BRK-B", "assetType": "etf"}])
        return HttpResult(200, {}, {"name": "Berkshire", "startDate": "1980-01-02"})

    tiingo = TiingoQuoteClient(api_token="tiingo-token", sender=tiingo_sender)
    looked = tiingo.symbol("US.BRK.B")
    assert looked.stock_type == "ETF"
    assert looked.code == "US.BRK.B"
    assert looked.listing_date == "1980-01-02"
    massive.close()
    rejected.close()
    tiingo.close()
