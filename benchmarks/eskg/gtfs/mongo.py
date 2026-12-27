"""Loopback-only historical MongoDB source adapter for sealed public fixtures."""

import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from tarfile import TarFile, TarInfo
from typing import BinaryIO

from pydantic import TypeAdapter

from eskg.gtfs.scenarios import TABLES, profiles
from eskg.gtfs.seed import Record, Tables

MONGO_IMAGE = (
    "docker.io/library/mongo@sha256:"
    "4ec86590eb438d37ab62fb09fffd7de4b98b4c78a80aafb2e7838c15e3b871ba"
)
_DOCUMENT = TypeAdapter(dict[str, str | None | dict[str, str]])
_KEYS = dict(zip(TABLES, (
    "agency_id", "service_id", "service_id", "feed_publisher_name", "trip_id",
    "route_id", "shape_id", "stop_id", "trip_id", "trip_id",
), strict=True))
_READ = r"""
set -euo pipefail
cd /tmp
mongod --version | grep -Fx 'db version v3.6.7' >&2
mkdir db
mongod --bind_ip 127.0.0.1 --dbpath /tmp/db --logpath /tmp/server.log \
    --wiredTigerCacheSizeGB 0.25 --fork >&2
tar --no-same-owner --no-same-permissions -xf -
for pair in "$@"; do
    name=${pair%:*}
    key=${pair#*:}
    for file in "$name"-??.json; do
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
            return tuple(k for k, fmt in zip(TABLES, sources, strict=True) if fmt == "mongo")
    return ()


def _identity(row: Record) -> bytes:
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).digest()


def collection(stream: BinaryIO, expected: list[Record]) -> list[Record]:
    """Check all lexical field values and duplicates independent of server order."""
    remaining = Counter(_identity(row) for row in expected)
    records: list[Record] = []
    for line in stream:
        document = _DOCUMENT.validate_json(line, strict=True)
        oid = document.pop("_id", None)
        if (not isinstance(oid, dict) or set(oid) != {"$oid"}
                or not re.fullmatch("[a-f0-9]{24}", oid["$oid"])):
            raise ValueError("Invalid generated document identity")
        row: Record = {}
        for key, value in document.items():
            if isinstance(value, dict):
                raise ValueError("Unexpected nested document")
            row[key] = value or None
        digest = _identity(row)
        if not remaining[digest]:
            raise ValueError("Unexpected MongoDB row")
        remaining[digest] -= 1
        records.append(row)
    if len(records) != len(expected):
        raise ValueError("Incomplete MongoDB result")
    return records


def read_documents(path: Path, tables: Tables, profile: str, mapping: bytes) -> None:
    """Replace only selected JSON transports with checked MongoDB query results."""
    names = selected(profile)
    if not names:
        return
    for name in names:
        selector = "db." + name + ".find( { '" + _KEYS[name] + "' : {$exists: 1} } )"
        if selector.encode() not in mapping:
            raise ValueError("MongoDB filter differs from xR2RML")
    request = path.with_suffix(".request")
    response = path.with_suffix(".response")
    with TarFile.open(path, "r:") as source, TarFile.open(request, "w") as archive:
        for member in source:
            for name in names:
                if not re.fullmatch(f"artifacts/{name}-[0-9][0-9]\\.json", member.name):
                    continue
                handle = source.extractfile(member)
                if handle is None or not member.isfile() or not 0 < member.size <= 16 << 20:
                    raise ValueError("Invalid MongoDB input")
                info = TarInfo(Path(member.name).name)
                info.size = member.size
                with handle:
                    archive.addfile(info, handle)
    command = [
        "docker", "run", "--rm", "-i", "--network=none", "--platform=linux/amd64",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=999:999",
        "--entrypoint=/bin/bash", MONGO_IMAGE, "-c", _READ, "madrid",
        *(f"{name}:{_KEYS[name]}" for name in names),
    ]
    with request.open("rb") as stdin, response.open("xb") as stdout:
        subprocess.run(command, stdin=stdin, stdout=stdout, check=True, timeout=600)
    pending = {name + ".ndjson": name for name in names}
    with TarFile.open(response, "r:") as archive:
        for member in archive:
            if (member.name not in pending or not member.isfile() or member.issparse()
                    or not 0 < member.size <= 512 << 20):
                raise ValueError("Unexpected MongoDB response")
            name = pending.pop(member.name)
            handle = archive.extractfile(member)
            if handle is None:
                raise ValueError("Missing MongoDB collection")
            with handle:
                tables[name] = collection(handle, tables[name])
    if pending:
        raise ValueError("Incomplete MongoDB response")
    request.unlink()
    response.unlink()
