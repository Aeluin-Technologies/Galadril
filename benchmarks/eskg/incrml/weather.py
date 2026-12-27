"""Intern repeated immutable KMI observation identities across full histories."""

import hashlib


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
