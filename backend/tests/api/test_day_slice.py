from backtest.api.routes import _build_chart_payload, _slice_day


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


def test_chart_payload_flattens_bars_and_fills() -> None:
    days: list[dict[str, object]] = [
        {
            "date": "2024-01-02",
            "bars": [
                {
                    "time": "09:35",
                    "open": 100.0,
                    "high": 102.0,
                    "low": 99.5,
                    "close": 101.0,
                    "volume": 1000,
                    "position": 10,
                    "pnlA": 0.0,
                    "pnlB": 10.0,
                },
                {
                    "time": "09:40",
                    "open": 101.0,
                    "high": 103.0,
                    "low": 100.5,
                    "close": 102.0,
                    "volume": 1500,
                    "position": 10,
                    "pnlA": 10.0,
                    "pnlB": 20.0,
                },
            ],
            "events": [
                {
                    "kind": "submit",
                    "side": "BUY",
                    "barIndex": 0,
                    "ts": "2024-01-02T09:35:00-05:00",
                    "price": 100.0,
                    "quantity": 10,
                    "orderId": 1,
                    "reasonCode": "SIGNAL_ENTRY",
                    "reason": "signal",
                },
                {
                    "kind": "fill",
                    "side": "BUY",
                    "barIndex": 0,
                    "ts": "2024-01-02T09:35:00-05:00",
                    "price": 100.0,
                    "quantity": 10,
                    "orderId": 1,
                    "fee": 0.1,
                    "reasonCode": "NEXT_OPEN_FILL",
                    "reason": "filled",
                },
            ],
        },
        {
            "date": "2024-01-03",
            "bars": [
                {
                    "time": "09:35",
                    "open": 102.0,
                    "high": 104.0,
                    "low": 101.0,
                    "close": 103.0,
                    "volume": 900,
                    "position": 0,
                    "pnlA": 20.0,
                    "pnlB": 30.0,
                }
            ],
            "events": [
                {
                    "kind": "fill",
                    "side": "SELL",
                    "barIndex": 0,
                    "ts": "2024-01-03T09:35:00-05:00",
                    "price": 103.0,
                    "quantity": 10,
                    "orderId": 2,
                    "fee": 0.1,
                    "realizedPnl": 29.8,
                    "reasonCode": "NEXT_OPEN_FILL",
                    "reason": "exit",
                }
            ],
        },
    ]
    payload = _build_chart_payload(days, "intraday")
    assert payload["resolution"] == "5m"
    assert payload["totalBars"] == 3
    bars = payload["bars"]
    fills = payload["fills"]
    assert isinstance(bars, list) and len(bars) == 3
    assert isinstance(fills, list) and len(fills) == 2
    assert fills[0]["barIndex"] == 0 and fills[0]["date"] == "2024-01-02"
    assert fills[1]["barIndex"] == 2 and fills[1]["date"] == "2024-01-03"


def test_chart_payload_aggregates_large_intraday_runs() -> None:
    days: list[dict[str, object]] = [
        {
            "date": f"2024-01-{day_idx + 1:02d}",
            "bars": [
                {
                    "time": f"{9 + (i * 5) // 60:02d}:{(i * 5) % 60:02d}",
                    "open": 100.0 + i,
                    "high": 105.0 + i,
                    "low": 98.0 + i,
                    "close": 101.0 + i,
                    "volume": 100,
                    "position": 5,
                    "pnlA": 1.0,
                    "pnlB": 2.0,
                }
                for i in range(80)
            ],
            "events": [
                {
                    "kind": "fill",
                    "side": "BUY",
                    "barIndex": 10,
                    "ts": f"2024-01-{day_idx + 1:02d}T10:20:00-05:00",
                    "price": 110.0,
                    "quantity": 5,
                    "orderId": day_idx + 1,
                    "reasonCode": "NEXT_OPEN_FILL",
                    "reason": "fill",
                }
            ]
            if day_idx == 2
            else [],
        }
        for day_idx in range(65)
    ]
    payload = _build_chart_payload(days, "intraday")
    assert payload["resolution"] == "1d_agg"
    assert payload["totalBars"] == 5200
    bars = payload["bars"]
    fills = payload["fills"]
    assert isinstance(bars, list) and len(bars) == 65
    assert bars[0]["open"] == 100.0
    assert bars[0]["high"] == 184.0
    assert bars[0]["low"] == 98.0
    assert bars[0]["close"] == 180.0
    assert bars[0]["volume"] == 8000.0
    assert isinstance(fills, list) and len(fills) == 1
    assert fills[0]["barIndex"] == 2


def test_chart_exposes_only_sleeve_fills_with_the_same_bar_index_mapping() -> None:
    base_bar = {
        "time": "09:35",
        "open": 100,
        "high": 102,
        "low": 98,
        "close": 101,
        "position": -5,
    }
    fill = {"kind": "fill", "barIndex": 1, "side": "BUY", "legId": "upside"}
    days = [
        {"date": "2024-01-02", "bars": [base_bar], "events": []},
        {
            "date": "2024-01-03",
            "bars": [base_bar, base_bar],
            "events": [],
            "legEvents": [{**fill, "kind": "submit"}, fill],
        },
    ]
    ordinary = _build_chart_payload(days, "intraday")
    assert ordinary["fills"] == []
    assert ordinary["legFills"] == [{**fill, "date": "2024-01-03", "barIndex": 2}]

    days[0]["bars"] *= 5000
    aggregate = _build_chart_payload(days, "intraday")
    assert aggregate["fills"] == []
    assert aggregate["legFills"] == [{**fill, "date": "2024-01-03", "barIndex": 1}]
    assert "legFills" not in _build_chart_payload(days[:1], "intraday")
    assert (
        _build_chart_payload([{**days[1], "legEvents": []}], "daily")["legFills"] == []
    )
