"""Locked official Madrid inputs. Nothing from the repository is executed."""

from dataclasses import dataclass
from hashlib import sha1
from pathlib import Path
from zipfile import ZipFile

COMMIT = "f391cf3d3594eb1671ae6f85e619036cdab3915c"
ARCHIVE = f"https://codeload.github.com/oeg-upm/gtfs-bench/zip/{COMMIT}"
ARCHIVE_SHA = "68179db0db4fefb866d061624d6a610bfc5ea93140c27f3c98f0ace85e550f23"
PREFIX = f"gtfs-bench-{COMMIT}/"
QUERIES = tuple(
    f"queries/{folder}q{number}.rq"
    for folder, count in (("simple/", 12), ("", 18))
    for number in range(1, count + 1)
)


@dataclass(frozen=True, slots=True)
class Member:
    """Git tree object name and exact byte length."""

    oid: str
    size: int


def inventory() -> dict[str, Member]:
    """Read the repository-owned subset of the pinned upstream tree."""
    records: dict[str, Member] = {}
    manifest = Path(__file__).with_name("source.tsv")
    for line in manifest.read_text(encoding="ascii").splitlines():
        oid, length, name = line.split("\t")
        if name in records or not 0 < int(length) <= 6_000_000:
            raise ValueError("Invalid source inventory")
        records[name] = Member(oid, int(length))
    if len(records) != 43 or not set(QUERIES).issubset(records):
        raise ValueError("Missing query or mapping")
    return records


def inspect_archive(path: Path, wanted: dict[str, Member]) -> dict[str, bytes]:
    """Read exact members only and reject missing, duplicate or altered objects."""
    found: dict[str, bytes] = {}
    with ZipFile(path) as archive:
        for entry in archive.infolist():
            if not entry.filename.startswith(PREFIX):
                continue
            name = entry.filename.removeprefix(PREFIX)
            member = wanted.get(name)
            if member is None:
                continue
            if name in found or entry.file_size != member.size:
                raise ValueError("Duplicate or mis-sized GTFS source")
            payload = archive.read(entry)
            framed = f"blob {len(payload)}\0".encode("ascii") + payload
            if sha1(framed, usedforsecurity=False).hexdigest() != member.oid:
                raise ValueError("Unexpected GTFS Git blob")
            found[name] = payload
    if found.keys() != wanted.keys():
        raise ValueError("Incomplete GTFS source")
    return found
