"""Intern repeated immutable KMI observation identities across full histories."""

import csv
import hashlib
import io
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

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
                self.add(state, row[0], "\x00".join(row[1:]).encode())
        if not state:
            raise ValueError("Empty weather release")
