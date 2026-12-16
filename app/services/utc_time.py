"""UTC boundary for historical naive-UTC SQL columns and aware API values.

Never interpret a naive stored value in the machine's local timezone. Keep the
existing SQL column types; an aware timestamp migration is a separate decision.
"""
from datetime import UTC, datetime


def aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def naive_utc(value: datetime) -> datetime:
    return aware_utc(value).replace(tzinfo=None)


def utc_now() -> datetime:
    return datetime.now(UTC)


def storage_now() -> datetime:
    return naive_utc(utc_now())
