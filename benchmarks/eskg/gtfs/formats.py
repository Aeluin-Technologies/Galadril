"""Key projections for the GTFS-100 four-source transport control."""

from collections import Counter
from collections.abc import Iterator
from typing import BinaryIO
from xml.etree import ElementTree

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _Visit(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    trip_id: str = Field(min_length=1)
    stop_id: str = Field(min_length=1)


_VISITS = TypeAdapter(list[_Visit])


def stop_visits(stream: BinaryIO) -> Iterator[tuple[str, str]]:
    """Read one bounded JSON chunk, preserving duplicates and lexical keys."""
    for visit in _VISITS.validate_json(stream.read()):
        yield visit.trip_id, visit.stop_id


def trip_routes(raw: bytes) -> dict[str, str]:
    """Project the composer's Category/Record trip records by primary key."""
    if b"<!" in raw or b"\x00" in raw:
        raise ValueError("Unexpected XML declarations")
    root = ElementTree.fromstring(raw)
    if root.tag != "Category" or not len(root):
        raise ValueError("Unexpected GTFS XML root")
    trips: dict[str, str] = {}
    for row in root:
        trip, route = row.findtext("trip_id"), row.findtext("route_id")
        if (
            row.tag != "Record"
            or not trip
            or not route
            or trip in trips
            or len(row.findall("trip_id")) != 1
            or len(row.findall("route_id")) != 1
        ):
            raise ValueError("Unexpected GTFS XML record")
        trips[trip] = route
    return trips


def join(
    routes: set[str],
    trips: dict[str, str],
    stops: set[str],
    visits: Iterator[tuple[str, str]],
) -> dict[str, int]:
    """Count reachable visits by route and reject missing foreign keys."""
    if not routes.issuperset(trips.values()):
        raise ValueError("Missing route")
    counts: Counter[str] = Counter()
    for trip, stop in visits:
        if trip not in trips or stop not in stops:
            raise ValueError("Missing trip or stop")
        counts[trips[trip]] += 1
    return dict(counts)
