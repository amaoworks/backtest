from backtest.api.routes import _slice_day


def test_daily_window_keeps_each_session_date() -> None:
    days: list[dict[str, object]] = [
        {
            "date": day,
            "bars": [
                {
                    "time": "16:00",
                    "open": 1,
                    "high": 2,
                    "low": 0.5,
                    "close": 1.5,
                    "position": 10,
                }
            ],
            "events": [],
        }
        for day in ("2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05")
    ]
    payload = _slice_day(days, "2024-01-03", "daily")
    bars = payload["bars"]
    assert isinstance(bars, list)
    assert [bar["time"] for bar in bars] == ["16:00", "16:00", "16:00", "16:00"]
    assert [bar["date"] for bar in bars] == [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
        "2024-01-05",
    ]
