"""Validate release-specific source selections before ordered materialization."""

import csv
import hashlib
import io
import json
import tarfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

from eskg.incrml.inventory import regular_files
from eskg.incrml.materialize import Snapshot
from eskg.incrml.replay import ordered

type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Name = Annotated[str, Field(min_length=1, max_length=256)]
type Fields = Annotated[tuple[Name, ...], Field(min_length=1, max_length=64)]
_JSON = TypeAdapter(JsonValue)
_MAX_RECORDS = 5_000_000


class Contract(BaseModel):
    """Only explicit immutable profile fields may participate."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )


class Entry(Contract):
    """One exact source member at a producer-authenticated position and time."""

    member: str = Field(min_length=1, max_length=1024)
    sha256: Digest
    version: int = Field(ge=0, le=28_761)
    instant_us: int = Field(ge=-(1 << 63), lt=1 << 63)
    table: Name


class Archive(Contract):
    """Reviewed archive pin and ordered roster, independent of physical order."""

    sha256: Digest
    members: tuple[Entry, ...] = Field(min_length=1, max_length=250_000)


class Table(Contract):
    """A stable key and measured fields for one complete snapshot relation."""

    name: Name
    kind: Literal["csv", "json"]
    keys: Fields
    values: Fields
    collection: tuple[Name, ...] = Field(default=(), max_length=16)
    delimiter: Literal[",", ";", "\t"] = ","


class Plan(Contract):
    """Reviewed binding of both arms to a common source projection."""

    prefix: Name
    record: Literal[10171157]
    tables: tuple[Table, ...] = Field(min_length=1, max_length=64)
    all_versions: Archive
    changes: Archive

    def check_pair(self) -> None:
        """Forbid comparing different release instants or source bytes."""

        def schedule(archive: Archive) -> tuple[tuple[int, int, str, str], ...]:
            return tuple(
                (m.version, m.instant_us, m.table, m.sha256)
                for m in archive.members
            )

        if schedule(self.all_versions) != schedule(self.changes):
            raise ValueError("Incompatible source coverage")


def _field(row: JsonValue, field: str) -> JsonValue:
    node = row
    for part in field.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ValueError("Missing selected field")
        node = node[part]
    if isinstance(node, (dict, list)):
        raise ValueError("Non-scalar source field")
    return node


def _rows(body: bytes, table: Table) -> Iterator[JsonValue]:
    if table.kind == "json":
        node = _JSON.validate_json(body, strict=True)
        for part in table.collection:
            if not isinstance(node, dict) or part not in node:
                raise ValueError("Missing collection")
            node = node[part]
        if not isinstance(node, list):
            raise ValueError("Expected complete JSON collection")
        yield from node
        return

    if table.collection:
        raise ValueError("CSV cannot have a collection path")
    reader = csv.reader(
        io.StringIO(body.decode("utf-8-sig"), newline=""),
        delimiter=table.delimiter,
        strict=True,
    )
    header = next(reader, list[str]())
    if not header or len(set(header)) != len(header):
        raise ValueError("Missing or repeated source columns")
    if not set((*table.keys, *table.values)).issubset(header):
        raise ValueError("Unknown CSV field")
    for record in reader:
        yield {key: value for key, value in zip(header, record, strict=True)}


def _encode(values: tuple[JsonValue, ...]) -> bytes:
    return json.dumps(
        values, allow_nan=False, separators=(",", ":"), ensure_ascii=False
    ).encode()


def project_table(
    body: bytes, table: Table, state: dict[bytes, bytes], remaining: int
) -> int:
    """Append keyed observations, failing on any duplicate or invalid field."""
    for index, row in enumerate(_rows(body, table)):
        if index >= remaining:
            raise ValueError("Unpacked projection exceeds record budget")
        ids = tuple(_field(row, name) for name in table.keys)
        if any(
            value in ("", None) or isinstance(value, (bool, float))
            for value in ids
        ):
            raise ValueError("Invalid source key")
        key = _encode((table.name, *ids))
        if key in state:
            raise ValueError("Duplicate record in release")
        state[key] = _encode(tuple(_field(row, name) for name in table.values))
    return len(state)


def _schedule(
    release: Archive, schema: tuple[Table, ...], count: int
) -> tuple[int, ...]:
    names = {row.name for row in schema}
    if (
        not names
        or len(names) != len(schema)
        or len(release.members) != count * len(names)
    ):
        raise ValueError("Incomplete source selection")
    positions: list[int] = []
    previous: int | None = None
    for offset in range(0, len(release.members), len(names)):
        group = release.members[offset : offset + len(names)]
        version, stamp = group[0].version, group[0].instant_us
        if (
            (previous is not None and stamp <= previous)
            or any(
                row.version != version or row.instant_us != stamp
                for row in group
            )
            or {row.table for row in group} != names
        ):
            raise ValueError("Invalid source sequence")
        previous = stamp
        positions.append(version)
    return ordered(positions, count)


def extract(
    path: Path, release: Archive, schema: tuple[Table, ...], count: int
) -> tuple[Snapshot, ...]:
    """Authenticate and project selected entries, refusing partial histories."""
    positions = _schedule(release, schema, count)
    tables = {table.name: table for table in schema}
    expected = {entry.member: entry for entry in release.members}
    if len(expected) != len(release.members):
        raise ValueError("Duplicate member in source selection")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != release.sha256:
            raise ValueError("Unexpected archive digest")
    states: dict[int, dict[bytes, bytes]] = {i: {} for i in positions}
    remaining = _MAX_RECORDS
    with tarfile.open(path, "r|xz", bufsize=1 << 20) as archive:
        for member in regular_files(archive):
            entry = expected.pop(str(PurePosixPath(member.name)), None)
            if entry is None:
                continue
            if member.size > 128 << 20:
                raise ValueError("Source member exceeds snapshot budget")
            reader = archive.extractfile(member)
            if reader is None:
                raise ValueError("Missing source member")
            with reader:
                body = reader.read()
            if hashlib.sha256(body).hexdigest() != entry.sha256:
                raise ValueError("Source member mismatch")
            state = states[entry.version]
            before = len(state)
            remaining -= (
                project_table(body, tables[entry.table], state, remaining)
                - before
            )
    if expected:
        raise ValueError("Missing source releases")
    return tuple(Snapshot(i, states[i]) for i in positions)
