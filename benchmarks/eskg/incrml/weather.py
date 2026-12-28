"""Intern repeated immutable KMI observation identities across full histories."""

import csv
import hashlib
import io
import json
import lzma
import re
import tarfile
import zlib
from pathlib import Path
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from eskg.incrml.inventory import regular_files

_ROW = TypeAdapter(Annotated[list[str], Field(min_length=11, max_length=11)])

HEADER = "FID,the_geom,code,timestamp,air_pressure,air_temperature,relative_humidity,precipitation,wind_speed,wind_direction,qc_flags".split(
    ","
)


class History:
    """Share repeated record bytes without ever consulting future memberships."""

    def __init__(self) -> None:
        self._index: dict[str, tuple[bytes, bytes]] = {}

    def add(
        self, state: dict[bytes, bytes], identity: str, properties: bytes
    ) -> None:
        """Forbid two events for the same key in one release or later revisions."""
        if not identity or len(identity) > 1024:
            raise ValueError("Invalid KMI measurement identity")
        digest = hashlib.sha256(properties).digest()
        if identity not in self._index:
            if len(self._index) >= 2_000_000:
                raise ValueError("Exceeded KMI observation budget")
            self._index[identity] = identity.encode(), digest
        key, value = self._index[identity]
        if digest != value or key in state:
            raise ValueError("Changed or duplicated KMI observation")
        state[key] = value

    def project(self, body: bytes, state: dict[bytes, bytes]) -> None:
        """Validate all CSV fields. Use NUL framing only after excluding NULs."""
        if b"\x00" in body:
            raise ValueError("Invalid weather framing")
        fids: set[str] = set()
        with io.TextIOWrapper(
            io.BytesIO(body), encoding="utf-8-sig", newline=""
        ) as stream:
            rows = csv.reader(stream, strict=True)
            if next(rows, None) != HEADER:
                raise ValueError("Invalid KMI measurement header")
            for record in rows:
                try:
                    row = _ROW.validate_python(record, strict=True)
                except ValidationError:
                    raise ValueError("Invalid KMI measurement width") from None
                if not row[2] or not row[3]:
                    raise ValueError("Incomplete KMI measurement")
                if not row[0] or row[0] in fids:
                    raise ValueError("Invalid or repeated KMI FID")
                fids.add(row[0])
                self.add(
                    state,
                    row[2] + "\x00" + row[3],
                    "\x00".join(row[1:]).encode(),
                )
        if not state:
            raise ValueError("Empty weather release")


class WeatherKeys:
    """Discover immutable keys by comparing complete files without logging values."""

    def __init__(self) -> None:
        self.previous: dict[tuple[str, str], bytes] = {}
        self.ids: set[str] = set()

    def inspect(self, body: bytes) -> dict[str, int]:
        """Aggregate overlap and change counts against the previous inspected file."""
        ids: set[str] = set()
        measurements: dict[tuple[str, str], bytes] = {}
        count = changed = matches = overlap = 0
        with io.TextIOWrapper(
            io.BytesIO(body), encoding="utf-8-sig", newline=""
        ) as stream:
            rows = csv.reader(stream, strict=True)
            if next(rows, None) != HEADER or b"\0" in body:
                raise ValueError("Invalid source framing")
            for row in rows:
                if len(row) != 11:
                    raise ValueError("Invalid record")
                identity = (row[2], row[3])
                digest = hashlib.sha256("\0".join(row[1:]).encode()).digest()
                if identity in self.previous:
                    matches += 1
                    changed += int(digest != self.previous[identity])
                count += 1
                overlap += int(row[0] in self.ids)
                ids.add(row[0])
                measurements[identity] = digest
        self.previous = measurements
        self.ids = ids
        return {
            "rows": count,
            "fids": len(ids),
            "measurements": len(measurements),
            "fid_overlap": overlap,
            "measurement_overlap": matches,
            "changed_measurements": changed,
        }


def diagnostics(path: Path) -> None:
    """Inspect three captures in physical order solely for schema discovery."""
    keys = WeatherKeys()
    positions = 0
    with (
        lzma.LZMAFile(path, "rb") as decoded,
        tarfile.open(fileobj=decoded, mode="r|", bufsize=65536) as archive,
    ):
        for member in regular_files(archive):
            if not re.fullmatch(
                r"KMI-CHANGE/data/shared/[0-9T:-]{19}", member.name
            ):
                continue
            if member.size > 256 << 20:
                raise ValueError("Oversized weather release")
            reader = archive.extractfile(member)
            if reader is None:
                raise ValueError("Missing selected member")
            with reader:
                print(json.dumps(keys.inspect(reader.read())), flush=True)
            positions += 1
            if positions == 3:
                return
    raise ValueError("Incomplete diagnostic sample")


def stash(root: Path, body: bytes) -> bytes:
    """Stage complete compressed releases in scratch, sharing repeated bodies."""
    digest = hashlib.sha256(body).digest()
    path = root / digest.hex()
    if not path.exists():
        with path.open("xb") as target:
            target.write(zlib.compress(body, level=1))
    return digest


def recover(root: Path, digest: bytes) -> bytes:
    """Authenticate each release before its sole chronological projection."""
    if len(digest) != 32:
        raise ValueError("Invalid staged release identity")
    decoder = zlib.decompressobj()
    body = decoder.decompress(
        (root / digest.hex()).read_bytes(), (256 << 20) + 1
    )
    if (
        not decoder.eof
        or decoder.unused_data
        or len(body) > 256 << 20
        or hashlib.sha256(body).digest() != digest
    ):
        raise ValueError("Invalid staged release")
    return body
