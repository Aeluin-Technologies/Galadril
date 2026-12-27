"""Loopback-only historical MongoDB source adapter for sealed public fixtures."""

import hashlib
import json
import re
import subprocess
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from tarfile import TarFile, TarInfo

from eskg.download import fetch
from eskg.gtfs.generated import IMAGE
from eskg.gtfs.partition import ShapeFiles
from eskg.gtfs.scenarios import TABLES, profiles
from eskg.gtfs.seed import Record, Tables
from pydantic import TypeAdapter

MONGO_IMAGE = IMAGE
MONGO_URL = "https://fastdl.mongodb.org/linux/mongodb-linux-x86_64-3.6.7.tgz"
MONGO_SHA = "590fb74dc25963136f6120c156b7b6ca31b4c3a082d02ab3056823a7e2d5af38"
_DOCUMENT = TypeAdapter(dict[str, str | None | dict[str, str]])
_KEYS: dict[str, str] = dict(
    zip(
        TABLES,
        (
            "agency_id",
            "service_id",
            "service_id",
            "feed_publisher_name",
            "trip_id",
            "route_id",
            "shape_id",
            "stop_id",
            "trip_id",
            "trip_id",
        ),
        strict=True,
    )
)
_READ = r"""
set -euo pipefail
cd /tmp
tar --no-same-owner --no-same-permissions -xf -
tar --no-same-owner --no-same-permissions -xzf mongo.tgz --strip-components=2 \
    mongodb-linux-x86_64-3.6.7/bin/{mongod,mongoimport,mongoexport}
export PATH=/tmp:/usr/bin:/bin
mongod --version | grep -Fx 'db version v3.6.7' >&2
mkdir db
mongod --bind_ip 127.0.0.1 --dbpath /tmp/db --logpath /tmp/server.log \
    --wiredTigerCacheSizeGB 0.25 --fork >&2
for pair in "$@"; do
    name=${pair%:*}
    key=${pair#*:}
    for file in "$name"-[0-9]*.json; do
        mongoimport --db madrid --collection "$name" --jsonArray --stopOnError --file "$file" >&2
    done
    mongoexport --db madrid --collection "$name" --query "{\"$key\":{\"\$exists\":true}}" \
        --out "$name.ndjson" >&2
done
tar -cf - -- *.ndjson
"""


def selected(profile: str) -> tuple[str, ...]:
    """Restrict the historical adapter to the declared MongoDB slots."""
    if profile == "mongo":
        return TABLES
    for index, sources in enumerate(profiles()[-5:]):
        if profile == f"live_{index}":
            return tuple(
                k
                for k, fmt in zip(TABLES, sources, strict=True)
                if fmt == "mongo"
            )
    return ()


def _identity(row: Record) -> bytes:
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    ).digest()


def collection(stream: Iterable[bytes], expected: list[Record]) -> list[Record]:
    """Check all lexical field values and duplicates independent of server order."""
    remaining = Counter(_identity(row) for row in expected)
    records: list[Record] = []
    for row in _documents(stream):
        digest = _identity(row)
        if not remaining[digest]:
            raise ValueError("Unexpected MongoDB row")
        remaining[digest] -= 1
        records.append(row)
    if len(records) != len(expected):
        raise ValueError("Incomplete MongoDB result")
    return records


def _documents(stream: Iterable[bytes]) -> Iterator[Record]:
    for line in stream:
        document = _DOCUMENT.validate_json(line, strict=True)
        oid = document.pop("_id", None)
        if (
            not isinstance(oid, dict)
            or set(oid) != {"$oid"}
            or not re.fullmatch("[a-f0-9]{24}", oid["$oid"])
        ):
            raise ValueError("Invalid generated document identity")
        row: Record = {}
        for key, value in document.items():
            if isinstance(value, dict):
                raise ValueError("Unexpected nested document")
            row[key] = value or None
        yield row


def read_documents(
    path: Path,
    tables: Tables,
    profile: str,
    mapping: bytes,
    *,
    shapes: tuple[ShapeFiles, ShapeFiles] | None = None,
) -> None:
    """Replace only selected JSON transports with checked MongoDB query results."""
    names = selected(profile)
    if not names:
        return
    for name in names:
        selector = (
            "db." + name + ".find( { '" + _KEYS[name] + "' : {$exists: 1} } )"
        )
        if selector.encode() not in mapping:
            raise ValueError("MongoDB filter differs from xR2RML")
    request = path.with_suffix(".request")
    response = path.with_suffix(".response")
    package = path.with_suffix(".tgz")
    fetch(MONGO_URL, package, max_bytes=128 << 20, sha256=MONGO_SHA)
    with (
        TarFile.open(path, "r:") as source,
        TarFile.open(request, "w") as archive,
    ):
        archive.add(package, arcname="mongo.tgz", recursive=False)
        package.unlink()
        for member in source:
            for name in names:
                if not re.fullmatch(
                    f"artifacts/{name}-[0-9][0-9][0-9]?\\.json", member.name
                ):
                    continue
                handle = source.extractfile(member)
                if (
                    handle is None
                    or not member.isfile()
                    or not 0 < member.size <= 16 << 20
                ):
                    raise ValueError("Invalid MongoDB input")
                info = TarInfo(Path(member.name).name)
                info.size = member.size
                with handle:
                    archive.addfile(info, handle)
    command = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--network=none",
        "--platform=linux/amd64",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=999:999",
        "--entrypoint=/bin/bash",
        MONGO_IMAGE,
        "-c",
        _READ,
        "madrid",
        *(f"{name}:{_KEYS[name]}" for name in names),
    ]
    with request.open("rb") as stdin, response.open("xb") as stdout:
        subprocess.run(
            command, stdin=stdin, stdout=stdout, check=True, timeout=600
        )
    pending = {name + ".ndjson": name for name in names}
    with TarFile.open(response, "r:") as archive:
        for member in archive:
            if (
                member.name not in pending
                or not member.isfile()
                or member.issparse()
                or not 0 < member.size <= 2 << 30
            ):
                raise ValueError("Unexpected MongoDB response")
            name = pending.pop(member.name)
            handle = archive.extractfile(member)
            if handle is None:
                raise ValueError("Missing MongoDB collection")
            with handle:
                if name == "SHAPES" and shapes is not None:
                    reference, returned = shapes
                    with returned:
                        for row in _documents(handle):
                            returned.add(row)
                    if (
                        returned.ids != reference.ids
                        or returned.sizes != reference.sizes
                    ):
                        raise ValueError("MongoDB shape membership changed")
                    for index in range(len(reference.paths)):
                        left = Counter(
                            _identity(row)
                            for row in reference.rows(index, reference.ids)
                        )
                        right = Counter(
                            _identity(row)
                            for row in returned.rows(index, returned.ids)
                        )
                        if left != right:
                            raise ValueError("MongoDB shape values changed")
                else:
                    tables[name] = collection(handle, tables[name])
    if pending:
        raise ValueError("Incomplete MongoDB response")
    request.unlink()
    response.unlink()
