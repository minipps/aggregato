"""Shared SQLAlchemy types for the supported SQLite and PostgreSQL databases."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, Dialect, Numeric, Row, Select, Uuid
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.types import TypeDecorator, TypeEngine

#: A row, or a query for rows, of any columns. ``Row[Any]`` would be one with a single column.
type AnyRow = Row[*tuple[Any, ...]]
type AnySelect = Select[*tuple[Any, ...]]

#: UUID primary keys: native ``uuid`` on Postgres, ``CHAR(32)`` on SQLite.
UUID_PK = Uuid(as_uuid=True)

#: Auto-increment keys. On SQLite the ``INTEGER`` variant matters: only that exact type aliases
#: rowid, and a ``BIGINT`` primary key silently stops auto-incrementing.
AUTO_PK: TypeEngine[int] = BigInteger().with_variant(sqlite.INTEGER(), "sqlite")

#: Foreign keys pointing at an ``AUTO_PK``. Same variant, so join types match on both dialects.
AUTO_FK: TypeEngine[int] = BigInteger().with_variant(sqlite.INTEGER(), "sqlite")


class UtcDateTime(TypeDecorator[datetime]):
    """An instant, always read back in UTC.

    SQLite has no timestamp type: it stores the clock reading and drops the offset. Converting to
    UTC on the way in keeps 23:00+02:00 from becoming 23:00 UTC, and the offset is put back on the
    way out, so callers never see a time without one.

    Raises:
        ValueError: A time without an offset was written or compared. It does not name an instant.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    @property
    def python_type(self) -> type[datetime]:
        return datetime

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("a stored time needs an offset")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


TIMESTAMP = UtcDateTime()

#: JSON with a ``JSONB`` variant on Postgres, where it is both smaller and indexable.
#:
#: Store Python ``None`` as SQL NULL, not the JSON value ``null``. Whole-work queries rely on
#: ``subject_ref IS NULL``; JSON null would not match that predicate. Fallback event upserts use the
#: separate canonical ``subject_ref_key`` column because JSON is not a portable conflict target.
JSON_COL: TypeEngine[Any] = JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)

#: Ratings and progress values use Decimal to avoid binary floating-point rounding between steps.
DECIMAL = Numeric(10, 4, asdecimal=True)
