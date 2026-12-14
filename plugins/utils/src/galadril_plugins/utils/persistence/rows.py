"""Validate SQLite result sets before admitting persisted values."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Protocol

from galadril_plugins.utils.errors import MailError


class _RowCursor(Protocol):
    """Exposes a driver result before the configured row factory is checked."""

    def fetchone(self) -> object: ...


class _RowColumns(Protocol):
    """Exposes SQLite values for projection-specific validation."""

    def __getitem__(self, column: str | int, /) -> object: ...


def read_row(row: object) -> sqlite3.Row:
    if not isinstance(row, sqlite3.Row):
        raise MailError("Stored mail record unavailable")
    return row


def fetch_row(cursor: _RowCursor) -> sqlite3.Row | None:
    row = cursor.fetchone()
    return None if row is None else read_row(row)


def query_row(
    db: sqlite3.Connection, query: str, parameters: tuple[object, ...] = ()
) -> sqlite3.Row | None:
    return fetch_row(db.execute(query, parameters))


def query_rows(
    db: sqlite3.Connection, query: str, parameters: tuple[object, ...] = ()
) -> Iterator[sqlite3.Row]:
    return map(read_row, db.execute(query, parameters))


def column[Value](
    row: _RowColumns, column: str | int, expected: type[Value]
) -> Value:
    """Checks a column's runtime type before using it as domain data."""
    value = row[column]
    if not isinstance(value, expected):
        raise MailError("Stored mail record unavailable")
    return value


def nullable_column[Value](
    row: _RowColumns, column: str, expected: type[Value]
) -> Value | None:
    """Preserves SQL NULL while checking the type of non-null values."""
    value = row[column]
    if value is not None and not isinstance(value, expected):
        raise MailError("Stored mail record unavailable")
    return value


def required_row(row: sqlite3.Row | None) -> sqlite3.Row:
    if row is None:
        raise MailError("Stored mail record unavailable")
    return row


def query_number(
    db: sqlite3.Connection, query: str, parameters: tuple[object, ...]
) -> int:
    return column(required_row(query_row(db, query, parameters)), 0, int)


def read_stored_value[Value](
    db: sqlite3.Connection,
    query: str,
    parameters: tuple[object, ...],
    expected: type[Value],
) -> Value | None:
    """Run an internal scalar query and validate the first column's type."""
    row = query_row(db, query, parameters)
    return None if row is None else column(row, 0, expected)
