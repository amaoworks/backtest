from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Literal
from zoneinfo import ZoneInfo

from backtest.strategies.parameters import Period

ET = ZoneInfo("America/New_York")

type Adjustment = Literal["qfq", "none", "unknown"]
type DataSource = Literal["futu", "upload", "prototype"]


def _hash_price(value: float) -> str:
    rounded = f"{value:.6f}"
    # Keep existing hashes for prices already represented exactly at six decimals.
    return rounded if float(rounded) == value else repr(value)


@dataclass(frozen=True, slots=True)
class Bar:
    trading_date: date
    ts_open: int
    ts_close: int
    time_label: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None

    def close_time_et(self) -> str:
        return (
            datetime.fromtimestamp(self.ts_close // 1_000_000_000, UTC)
            .astimezone(ET)
            .isoformat()
        )


@dataclass(frozen=True, slots=True)
class Snapshot:
    symbol: str
    period: Period
    adjustment: Adjustment
    source: DataSource
    bars: tuple[Bar, ...]
    upload_id: str | None = None
    session: Literal["RTH"] = "RTH"

    def content_hash(self, bars: tuple[Bar, ...]) -> str:
        digest = sha256(
            f"{self.symbol}|{self.period}|{self.adjustment}|{self.session}\n".encode()
        )
        for bar in bars:
            # Assign both cases new encodings so neither can reuse an ambiguous snapshot.
            if bar.volume is None:
                volume = "missing"
            elif bar.volume == 0:
                volume = "0.0"
            else:
                volume = str(float(bar.volume))
            line = (
                f"{bar.ts_close}|{_hash_price(bar.open)}|{_hash_price(bar.high)}|"
                f"{_hash_price(bar.low)}|{_hash_price(bar.close)}|{volume}\n"
            )
            digest.update(line.encode())
        return digest.hexdigest()
