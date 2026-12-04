# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from backtest.data.snapshot import Bar


def write_bars(path: Path, bars: Sequence[Bar]) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "trading_date": bar.trading_date.isoformat(),
            "ts_open": bar.ts_open,
            "ts_close": bar.ts_close,
            "time_label": bar.time_label,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
        }
        for bar in bars
    ]
    table = pa.Table.from_pylist(rows, schema=_schema())
    temporary = path.with_suffix(path.suffix + ".tmp")
    pq.write_table(table, temporary)
    temporary.replace(path)


def read_bars(path: Path) -> list[Bar]:
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    rows = table.to_pylist()
    bars: list[Bar] = []
    for row in rows:
        volume = row["volume"]
        bars.append(
            Bar(
                date.fromisoformat(str(row["trading_date"])),
                int(row["ts_open"]),
                int(row["ts_close"]),
                str(row["time_label"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                None if volume is None else float(volume),
            )
        )
    return bars


def _schema() -> object:
    import pyarrow as pa

    return pa.schema(
        [
            ("trading_date", pa.string()),
            ("ts_open", pa.int64()),
            ("ts_close", pa.int64()),
            ("time_label", pa.string()),
            ("open", pa.float64()),
            ("high", pa.float64()),
            ("low", pa.float64()),
            ("close", pa.float64()),
            ("volume", pa.float64()),
        ]
    )
