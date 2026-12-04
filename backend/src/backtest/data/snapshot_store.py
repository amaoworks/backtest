import json
from pathlib import Path

from backtest.data.parquet_io import read_bars, write_bars
from backtest.data.snapshot import Adjustment, DataSource, Snapshot
from backtest.strategies.schemas import Period


def store_snapshot(root: Path, snapshot: Snapshot) -> str:
    digest = snapshot.content_hash(snapshot.bars)
    directory = root / "snapshots" / digest[:2]
    path = directory / f"{digest}.parquet"
    meta_path = directory / f"{digest}.json"
    if not path.exists():
        write_bars(path, snapshot.bars)
        meta_path.write_text(
            json.dumps(
                {
                    "symbol": snapshot.symbol,
                    "period": snapshot.period,
                    "adjustment": snapshot.adjustment,
                    "source": snapshot.source,
                    "upload_id": snapshot.upload_id,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return digest


def load_snapshot(root: Path, digest: str) -> Snapshot:
    directory = root / "snapshots" / digest[:2]
    meta = json.loads((directory / f"{digest}.json").read_text(encoding="utf-8"))
    period: Period = meta["period"]
    adjustment: Adjustment = meta["adjustment"]
    source: DataSource = meta["source"]
    return Snapshot(
        str(meta["symbol"]),
        period,
        adjustment,
        source,
        tuple(read_bars(directory / f"{digest}.parquet")),
        None if meta.get("upload_id") is None else str(meta["upload_id"]),
    )
