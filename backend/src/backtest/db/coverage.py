from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backtest.db.models import CoverageSegment


class CoverageStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def generation(
        self, symbol: str, period: str, adjustment: str, *, namespace: str = "futu"
    ) -> int:
        values = self.session.scalars(
            select(CoverageSegment.generation).where(
                CoverageSegment.namespace == namespace,
                CoverageSegment.symbol == symbol,
                CoverageSegment.period == period,
                CoverageSegment.adjustment == adjustment,
            )
        ).all()
        return max(values, default=0)

    def ranges(
        self,
        symbol: str,
        period: str,
        adjustment: str,
        generation: int,
        *,
        namespace: str = "futu",
    ) -> list[tuple[date, date]]:
        rows = self.session.scalars(
            select(CoverageSegment)
            .where(
                CoverageSegment.namespace == namespace,
                CoverageSegment.symbol == symbol,
                CoverageSegment.period == period,
                CoverageSegment.adjustment == adjustment,
                CoverageSegment.generation == generation,
            )
            .order_by(CoverageSegment.start_date)
        ).all()
        return [(row.start_date, row.end_date) for row in rows]

    def replace(
        self,
        symbol: str,
        period: str,
        adjustment: str,
        generation: int,
        ranges: list[tuple[date, date]],
        fetched_at: datetime,
        *,
        namespace: str = "futu",
    ) -> None:
        self.session.execute(
            delete(CoverageSegment).where(
                CoverageSegment.namespace == namespace,
                CoverageSegment.symbol == symbol,
                CoverageSegment.period == period,
                CoverageSegment.adjustment == adjustment,
                CoverageSegment.generation == generation,
            )
        )
        for start, end in ranges:
            self.session.add(
                CoverageSegment(
                    namespace=namespace,
                    symbol=symbol,
                    period=period,
                    adjustment=adjustment,
                    generation=generation,
                    start_date=start,
                    end_date=end,
                    fetched_at=fetched_at,
                )
            )
        self.session.flush()

    def symbols_since(self, since: datetime) -> set[str]:
        values = self.session.scalars(
            select(CoverageSegment.symbol).where(CoverageSegment.fetched_at >= since)
        ).all()
        return set(values)
