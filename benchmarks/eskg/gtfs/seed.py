"""Read the pinned unscaled MySQL seed as data. Never execute its SQL."""

import re
from collections.abc import Iterator

from eskg.gtfs.scenarios import TABLES, Fixture

type Value = str | None
type Record = dict[str, Value]
type Tables = dict[str, list[Record]]

_LITERAL = re.compile(
    r"NULL|-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|'(?:[^'\\]|\\.|'')*'"
)
_TRANSLATE = {
    "0": "\x00",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "Z": "\x1a",
}


def _decode(raw: str) -> Value:
    if raw == "NULL":
        return None
    if not raw.startswith("'"):
        return raw
    return re.sub(
        r"\\(.)|''",
        lambda m: _TRANSLATE.get(m[1], m[1]) if m[1] else "'",
        raw[1:-1],
    )


def parse_rows(body: str) -> Iterator[tuple[Value, ...]]:
    """Parse only the literal tuples of a mysqldump extended INSERT."""
    pos = 0
    while body.startswith("(", pos):
        row: list[Value] = []
        while True:
            token = _LITERAL.match(body, pos + 1)
            if token is None or len(row) >= 64:
                raise ValueError("Malformed GTFS SQL literal")
            row.append(_decode(token[0]))
            pos = token.end()
            if not body.startswith(",", pos):
                break
        if not body.startswith(")", pos):
            raise ValueError("Malformed GTFS SQL row")
        yield tuple(row)
        pos += 1
        if pos == len(body) - 1 and body[pos] == ";":
            return
        if not body.startswith(",", pos):
            break
        pos += 1
    raise ValueError("Unexpected SQL delimiter")


def seed(dump: bytes) -> Tables:
    """Read each GTFS table under its own declared column names."""
    tables: Tables = {table: [] for table in TABLES}
    columns: dict[str, list[str]] = {}
    current = ""
    for line in dump.decode("utf-8-sig").split("\n"):
        line = line.strip()
        create = re.match(r"CREATE TABLE `(\w+)` \(", line)
        if create:
            current = create[1].upper()
            columns[current] = []
            continue
        column = re.match(r"`(\w+)` ", line)
        if current and column:
            columns[current].append(column[1].lower())
        if line.startswith(")"):
            current = ""
        if line.startswith("INSERT INTO "):
            insert = re.match(r"INSERT INTO `(\w+)` VALUES ", line)
            if insert is None:
                raise ValueError("Unknown GTFS insert shape")
            table = insert[1].upper()
            if table not in tables:
                raise ValueError("Unexpected GTFS table")
            fields = columns[table]
            if len(set(fields)) != len(fields):
                raise ValueError("Duplicate column")
            for row in parse_rows(line[insert.end() :]):
                tables[table].append(dict(zip(fields, row, strict=True)))
    if set(columns) != set(TABLES) or not any(tables.values()):
        raise ValueError("Incomplete GTFS seed")
    return tables


def required(row: Record, field: str) -> str:
    """Reject missing keys instead of inferring an identity from row order."""
    value = row[field]
    if not value:
        raise ValueError("GTFS key absent")
    return value


def fixture(tables: Tables) -> Fixture:
    """Extract the change projection using native GTFS keys."""
    return Fixture(
        tuple(required(r, "route_id") for r in tables["ROUTES"]),
        tuple(
            (required(r, "service_id"), required(r, "monday"))
            for r in tables["CALENDAR"]
        ),
        tuple(
            (
                required(r, "trip_id"),
                required(r, "route_id"),
                required(r, "service_id"),
            )
            for r in tables["TRIPS"]
        ),
    )
