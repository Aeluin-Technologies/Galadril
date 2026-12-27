"""Intern repeated immutable KMI observation identities across full histories."""

import hashlib
import json
from typing import TypedDict

from pydantic import JsonValue, TypeAdapter, ValidationError


class _Feature(TypedDict):
    id: str
    properties: dict[str, JsonValue]


class _Collection(TypedDict):
    features: list[_Feature]


_COLLECTION = TypeAdapter(_Collection)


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
            if len(self._index) >= 1_000_000:
                raise ValueError("Exceeded KMI observation budget")
            self._index[identity] = identity.encode(), digest
        key, value = self._index[identity]
        if digest != value or key in state:
            raise ValueError("Changed or duplicated KMI observation")
        state[key] = value

    def project(self, body: bytes, state: dict[bytes, bytes]) -> None:
        """Hash complete feature properties under the original observation key."""
        try:
            batch = _COLLECTION.validate_json(body, strict=True)
        except ValidationError:
            raise ValueError("Invalid KMI measurement collection") from None
        if not 0 < len(batch["features"]) <= 500_000:
            raise ValueError("Unexpected feature count")
        for record in batch["features"]:
            value = json.dumps(
                record["properties"],
                sort_keys=True,
                allow_nan=False,
                separators=(",", ":"),
            ).encode()
            self.add(state, record["id"], value)
