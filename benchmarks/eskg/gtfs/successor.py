"""Expand the frozen edit projection into complete dependent source rows."""

from eskg.gtfs.scenarios import Change, Fixture
from eskg.gtfs.seed import Record, Tables, fixture, required

_CLONE = "eskg-copy:"


def _copy_rows(rows: list[Record], field: str, keys: set[str]) -> list[Record]:
    copied: list[Record] = []
    for row in rows:
        key = required(row, field)
        if key in keys:
            copied.append(row.copy())
        if _CLONE + key in keys:
            copied.append({**row, field: _CLONE + key})
    return copied


def _stations(tables: Tables) -> set[str]:
    needed = {required(r, "stop_id") for r in tables["STOP_TIMES"]}
    parents = {
        required(r, "stop_id"): r.get("parent_station") for r in tables["STOPS"]
    }
    pending = list(needed)
    while pending:
        parent = parents[pending.pop()]
        if parent and parent not in needed:
            needed.add(parent)
            pending.append(parent)
    return needed


def _shapes(tables: Tables) -> set[str]:
    return {shape for row in tables["TRIPS"] if (shape := row.get("shape_id"))}


def expand(base: Tables, change: Change) -> Tables:
    """Copy dependent rows and retire only newly unreferenced stops and shapes."""
    return expand_state(base, change.after)


def expand_state(base: Tables, target: Fixture) -> Tables:
    """Expand only the projection obtained from a delivered input."""
    target.validate()
    routes = set(target.routes)
    calendars = dict(target.calendar)
    trips = {t: (r, s) for t, r, s in target.trips}
    result = base.copy()
    result["ROUTES"] = _copy_rows(base["ROUTES"], "route_id", routes)
    result["CALENDAR"] = _copy_rows(
        base["CALENDAR"], "service_id", set(calendars)
    )
    for row in result["CALENDAR"]:
        row["monday"] = calendars[required(row, "service_id")]
    exceptions = {required(r, "service_id") for r in base["CALENDAR_DATES"]}
    independent = exceptions - {
        required(r, "service_id") for r in base["CALENDAR"]
    }
    result["CALENDAR_DATES"] = _copy_rows(
        base["CALENDAR_DATES"], "service_id", independent | calendars.keys()
    )
    for name in ("TRIPS", "STOP_TIMES", "FREQUENCIES"):
        result[name] = _copy_rows(base[name], "trip_id", set(trips))
    for row in result["TRIPS"]:
        route, service = trips[required(row, "trip_id")]
        row["route_id"] = route
        row["service_id"] = service
    removed = _shapes(base) - _shapes(result)
    result["SHAPES"] = [
        row
        for row in base["SHAPES"]
        if required(row, "shape_id") not in removed
    ]
    retired = _stations(base) - _stations(result)
    result["STOPS"] = [
        row for row in base["STOPS"] if required(row, "stop_id") not in retired
    ]
    if fixture(result).rows() != target.rows():
        raise ValueError(
            "Full successor differs from expected route projection"
        )
    return result
