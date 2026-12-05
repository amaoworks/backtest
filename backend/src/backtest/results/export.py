import csv
import io
import json
from pathlib import Path
from typing import Any

from backtest.results.builder import BacktestResult
from backtest.results.metrics import OverviewDay

_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.startswith(_FORMULA):
        return "'" + text
    return text


def trades_csv(result: BacktestResult) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "date",
            "time",
            "side",
            "price",
            "quantity",
            "order_id",
            "fee",
            "realized_pnl",
            "reason",
            "reason_code",
        ]
    )
    for day in result["days"]:
        for event in day["events"]:
            if event["kind"] != "fill":
                continue
            stamp = event["ts"]
            clock = (
                stamp[11:16] if "T" in stamp else day["bars"][event["barIndex"]]["time"]
            )
            writer.writerow(
                [
                    csv_cell(day["date"]),
                    csv_cell(clock),
                    csv_cell(event["side"]),
                    csv_cell(event["price"]),
                    csv_cell(event["quantity"]),
                    csv_cell(event["orderId"]),
                    csv_cell(event.get("fee", "")),
                    csv_cell(event.get("realizedPnl", "")),
                    csv_cell(event["reason"]),
                    csv_cell(event["reasonCode"]),
                ]
            )
    return buffer.getvalue().encode("utf-8-sig")


def write_result_tree(
    directory: Path, result: BacktestResult, overview: list[OverviewDay]
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    summary = {key: value for key, value in result.items() if key != "days"}
    _dump(directory / "summary.json", summary)
    _dump(directory / "overview.json", overview)
    days = directory / "days"
    days.mkdir(exist_ok=True)
    if result["granularity"] == "daily":
        _dump(days / "all.json", result["days"])
    else:
        for day in result["days"]:
            _dump(days / f"{day['date']}.json", day)
    payload = json.dumps(
        result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    import gzip

    (directory / "result.json.gz").write_bytes(gzip.compress(payload))
    (directory / "log.txt").write_text("succeeded\n", encoding="utf-8")


def write_error(directory: Path, code: str, message: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    _dump(directory / "error.json", {"code": code, "message": message})
    (directory / "log.txt").write_text(f"{code}: {message}\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        encoding="utf-8",
    )
