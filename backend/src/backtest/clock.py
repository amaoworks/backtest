from datetime import UTC, datetime, timedelta


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def aware_now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


IDLE_SESSION = timedelta(hours=8)
ABSOLUTE_SESSION = timedelta(hours=24)
HEARTBEAT_STALE = timedelta(seconds=60)
WORKER_HEALTH = timedelta(seconds=30)
FUTU_HEALTH = timedelta(seconds=150)
RETENTION = timedelta(days=7)
AUDIT_RETENTION = timedelta(days=180)
