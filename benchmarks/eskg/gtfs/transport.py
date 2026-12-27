"""Compare the publisher SQL import and mixed-source join with verified CSV."""

import csv
import hashlib
import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from tarfile import TarFile
from tempfile import TemporaryDirectory

from eskg.gtfs.formats import join, stop_visits, trip_routes
from eskg.gtfs.generated import (
    IMAGE,
    SCALE_100,
    Product,
    generate,
    verify_counts,
)
from eskg.gtfs.scenarios import TABLES, profiles
from eskg.gtfs.source import COMMIT

_CSV = ("ROUTES.csv", "TRIPS.csv", "STOPS.csv", "STOP_TIMES.csv")
_PARTS = tuple(f"visits-{part:02}.json" for part in range(12))


def _read(archive: TarFile, name: str) -> bytes:
    stream = archive.extractfile(name)
    if stream is None:
        raise ValueError("Missing source")
    with stream:
        return stream.read()


def _rows(
    archive: TarFile, name: str, *columns: str
) -> Iterator[tuple[str, ...]]:
    raw = _read(archive, name)
    if hashlib.sha256(raw).hexdigest() != SCALE_100[name.removesuffix(".csv")]:
        raise ValueError("CSV identity changed")
    with io.TextIOWrapper(
        io.BytesIO(raw), encoding="utf-8-sig", newline=""
    ) as stream:
        reader = csv.reader(stream, strict=True)
        headers = next(reader)
        indexes = [headers.index(column) for column in columns]
        for row in reader:
            if len(headers) != len(row) or not all(row[i] for i in indexes):
                raise ValueError("Invalid CSV join keys")
            yield tuple(row[i] for i in indexes)


def _counts(archive: TarFile, name: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in _read(archive, name).decode().splitlines():
        key, value = line.split("\t")
        if not key or key in counts or not value.isdecimal():
            raise ValueError("Unexpected SQL result")
        counts[key] = int(value)
    return counts


def _visits(archive: TarFile) -> Iterator[tuple[str, str]]:
    for name in _PARTS:
        yield from stop_visits(io.BytesIO(_read(archive, name)))


def _validate(archive: TarFile, product: Product) -> None:
    names = {"counts.tsv", "result.tsv", *_CSV}
    if product == Product.MIXED:
        names.update(("routes.tsv", "TRIPS.xml", *_PARTS))
    for member in archive:
        if (
            member.name not in names
            or not member.isfile()
            or member.issparse()
            or not 0 < member.size <= 64 << 20
        ):
            raise ValueError("Unexpected transport data")
        names.remove(member.name)
    if names:
        raise ValueError("Incomplete transport data")
    counts = _counts(archive, "counts.tsv")
    print(json.dumps({"mysql_counts": counts}), flush=True)
    verify_counts(100, counts)
    routes = {route for (route,) in _rows(archive, "ROUTES.csv", "route_id")}
    trips = {
        trip: route
        for trip, route in _rows(archive, "TRIPS.csv", "trip_id", "route_id")
    }
    stops = {stop for (stop,) in _rows(archive, "STOPS.csv", "stop_id")}
    visits = (
        (trip, stop)
        for trip, stop in _rows(archive, "STOP_TIMES.csv", "trip_id", "stop_id")
    )
    reference = join(routes, trips, stops, visits)
    if sum(reference.values()) != counts["STOP_TIMES"] or reference != _counts(
        archive, "result.tsv"
    ):
        raise ValueError("CSV and MySQL join counts differ")

    projection: dict[str, str] = {}
    if product == Product.MIXED:
        layout: dict[str, str] = dict(zip(TABLES, profiles()[-1], strict=True))
        projection = {
            name.removesuffix(".csv"): layout[name.removesuffix(".csv")]
            for name in _CSV
        }
        if tuple(projection.values()) != ("sql", "xml", "csv", "json"):
            raise ValueError("Frozen transport profile changed")
        sql_routes = _read(archive, "routes.tsv").decode().splitlines()
        xml_trips = trip_routes(_read(archive, "TRIPS.xml"))
        if (
            set(sql_routes) != routes
            or len(sql_routes) != len(routes)
            or xml_trips != trips
        ):
            raise ValueError("Transport keys diverged")
        if (
            join(set(sql_routes), xml_trips, stops, _visits(archive))
            != reference
        ):
            raise ValueError("Cross-format counts differ")

    print(
        json.dumps(
            {
                "image": IMAGE,
                "revision": COMMIT,
                "scale": 100,
                "scope": product,
                "projection": projection,
                "groups": len(reference),
                "visits": sum(reference.values()),
                "sha256": hashlib.sha256(
                    json.dumps(reference, sort_keys=True).encode()
                ).hexdigest(),
            },
            sort_keys=True,
        )
    )


def main(product: Product) -> None:
    """Process a single fully generated scale without retaining SHAPES in Python."""
    if product not in (Product.SQL, Product.MIXED):
        raise ValueError("Expected SQL or mixed projection")
    with TemporaryDirectory(dir="/tmp") as work:
        path = Path(work) / "projection.tar"
        generate(path, 100, product)
        with TarFile.open(path, "r:") as archive:
            _validate(archive, product)


if __name__ == "__main__":
    main(Product(sys.argv[1]))
