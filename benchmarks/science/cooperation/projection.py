"""Pre-outcome channel projections for two alternative register sources."""

from dataclasses import dataclass
from hashlib import sha256
from math import comb

from science.allocation.panel import Pair, Panel, Row
from science.registers.cohorts import Comparison
from science.registers.triads import Booking

type Sources = tuple[tuple[Row, ...], tuple[Row, ...]]
type Roster = tuple[Booking, ...]
_LAYOUTS = b"0\t0\t1\t2\n1\t0\t1\t3\n"


@dataclass(frozen=True, slots=True)
class Projected:
    """The entire allowed linker payload, checked again after transport."""

    layout: int
    sources: Sources
    audits: tuple[int, int]

    @classmethod
    def blind(cls, panel: Panel) -> "Projected":
        """Drop all baselines and responses without inspecting their values."""
        return cls(panel.layout, panel.sources, panel.audits)

    def __post_init__(self) -> None:
        if (
            type(self.layout) is not int
            or self.layout not in (0, 1)
            or len(self.audits) != 2
            or any(type(n) is not int or not 0 <= n <= 32 for n in self.audits)
            or len(self.sources) != 2
            or any(len(source) != 24 for source in self.sources)
        ):
            raise ValueError("Invalid register frame")
        aliases: set[str] = set()
        for source in self.sources:
            for row in source:
                if len(row) != 3:
                    raise ValueError("Missing comparison")
                for pair in row:
                    if pair.alias in aliases or len(pair.receipt) != 4:
                        raise ValueError("Repeated or incomplete measurement")
                    aliases.add(pair.alias)
                    for column in (2, 3):
                        _pair(pair, column).validate_measurement()


def _pair(raw: Pair, column: int) -> Comparison:
    return Comparison(
        raw.alias, raw.intake, (*raw.receipt[:2], raw.receipt[column])
    )


@dataclass(frozen=True, slots=True)
class Mandate:
    """Checked GOL role alignment and the ESKG historical read at revision one."""

    layout: int
    birth: int
    audits: tuple[int, int]
    receipt: str

    @classmethod
    def verify(cls, data: Projected, roles: bytes, history: bytes) -> "Mandate":
        """Cross-check both peers against the flat export before using either."""
        left, right = data.audits
        body = (
            b"galadril/audit/v1\0"
            + (1).to_bytes(8, "big")
            + b"left\0"
            + bytes([left])
            + b"right\0"
            + bytes([right])
        )
        digest = sha256(body).hexdigest()
        if (
            roles != _LAYOUTS
            or history != f"{left}\t{right}\t{digest}\n".encode()
        ):
            raise ValueError("Unverified role or historical projection")
        column = int(roles.splitlines()[data.layout].split(b"\t")[3])
        return cls(data.layout, column, data.audits, digest)


def _roster(rows: tuple[Row, ...], column: int) -> Roster:
    return tuple(
        Booking(_pair(a, column), _pair(b, column), _pair(c, column))
        for a, b, c in rows
    )


def challenged(left: Roster, right: Roster) -> bool:
    """Challenge historical preference for left on paired pre-outcome readings.

    A one-sided exact sign test at .05 assumes exchangeable readings within
    each independent booking under the null. The diagnostic can select a
    source. It cannot certify linkage or attribute the cause of a shift.
    """
    wins = losses = 0
    for a, b in zip(left, right, strict=True):
        delta = sum(b.fields()) - sum(a.fields())
        wins += int(delta > 0)
        losses += int(delta < 0)
    n = wins + losses
    return 20 * sum(comb(n, k) for k in range(wins, n + 1)) <= (1 << n)


def project(data: Projected, mandate: Mandate) -> dict[str, Roster]:
    """Build four ablations plus an independent flat and a challenge policy."""
    if (
        data.layout != mandate.layout
        or data.audits != mandate.audits
        or mandate.birth != data.layout + 2
    ):
        raise ValueError("Mismatched scientific cut")
    source = int(mandate.audits[1] < mandate.audits[0])
    past = _roster(data.sources[source], mandate.birth)
    other = _roster(data.sources[1 - source], mandate.birth)
    matched = _roster(
        data.sources[int(data.audits[1] < data.audits[0])],
        3 if data.layout else 2,
    )
    if matched != past:
        raise ValueError("Unequal information in the flat export")
    return {
        "A": _roster(data.sources[0], 2),
        "AG": _roster(data.sources[0], mandate.birth),
        "AE": _roster(data.sources[source], 2),
        "AGE": past,
        "matched": matched,
        "challenge": other if challenged(past, other) else past,
    }


def identical_inputs(data: Projected, mandate: Mandate) -> dict[str, Roster]:
    """Cross typed and flat delivery while holding the facts constant.

    All paths receive the complete field dictionary and both historical
    counts. Only verified projections may share a sealed LI exchange.
    """
    typed_source = int(mandate.audits[1] < mandate.audits[0])
    flat_source = min(range(2), key=data.audits.__getitem__)
    flat_column = 3 if data.layout else 2
    if (
        mandate.layout != data.layout
        or mandate.audits != data.audits
        or mandate.birth != flat_column
        or typed_source != flat_source
    ):
        raise ValueError("Flat and typed facts differ")
    return {
        "A": _roster(data.sources[flat_source], flat_column),
        "AG": _roster(data.sources[flat_source], mandate.birth),
        "AE": _roster(data.sources[typed_source], flat_column),
        "AGE": _roster(data.sources[typed_source], mandate.birth),
    }
