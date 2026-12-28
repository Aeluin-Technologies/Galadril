"""VVC board availability and publication identities from complete XML feeds."""

import hashlib
from xml.etree import ElementTree


def _text(board: ElementTree.Element, field: str) -> str:
    values = board.findall(".//" + field)
    if len(values) != 1 or not values[0].text:
        raise ValueError(
            f"Missing or ambiguous board field {field} ({len(values)})"
        )
    result = values[0].text.strip()
    if not result or len(result) > 256:
        raise ValueError("Invalid board field")
    return result


class Boards:
    """Track a fixed roster so that absence cannot silently retract a message."""

    def __init__(self, *, by_board: bool = False) -> None:
        self._by_board = by_board
        self._boards: dict[str, bytes] = {}
        self._timestamps: dict[str, bytes] = {}
        self._roster: frozenset[str] | None = None
        self._keys: dict[tuple[str, str], bytes] = {}

    def project(self, body: bytes, state: dict[bytes, bytes]) -> None:
        """Reject entity declarations, unknown service flags and missing boards."""
        if b"<!DOCTYPE" in body or b"<!ENTITY" in body or b"\x00" in body:
            raise ValueError("Unsupported XML declaration or encoding")
        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError:
            raise ValueError("Malformed traffic XML") from None
        seen: set[str] = set()
        for board in root.iter("rss_bord"):
            name = _text(board, "abbameldanaam")
            if name in seen:
                raise ValueError("Duplicate board")
            seen.add(name)
            service = _text(board, "inDienst").lower()
            if service in {"0", "false", "nee"}:
                continue
            if service not in {"1", "true", "ja"}:
                raise ValueError("Unrecognized service flag")
            stamp = _text(board, "bevestigde_boodschap/laatst_gewijzigd")
            if self._by_board:
                if len(self._timestamps) >= 2_000_000:
                    raise ValueError("Timestamp budget exceeded")
                key = self._boards.setdefault(name, name.encode())
                state[key] = self._timestamps.setdefault(stamp, stamp.encode())
                continue
            pair = (name, stamp)
            if pair not in self._keys:
                if len(self._keys) >= 2_000_000:
                    raise ValueError("Traffic publication limit exceeded")
                self._keys[pair] = hashlib.sha256(
                    (name + "\x00" + stamp).encode()
                ).digest()
            state[self._keys[pair]] = b"active"
        if not seen or (
            self._roster is not None and frozenset(seen) != self._roster
        ):
            raise ValueError("Incomplete or changed board roster")
        if self._roster is None:
            self._roster = frozenset(seen)
