"""Deterministic Madrid edit extension over route, calendar and trip keys."""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from itertools import product

FORMATS = ("mongo", "csv", "json", "xml", "sql")
TABLES = (
    "AGENCY",
    "CALENDAR",
    "CALENDAR_DATES",
    "FEED_INFO",
    "FREQUENCIES",
    "ROUTES",
    "SHAPES",
    "STOPS",
    "STOP_TIMES",
    "TRIPS",
)
RATES: tuple[int, ...] = (0, 1, 5, 25, 50, 75, 100)


class Operation(StrEnum):
    """Single edit family or the frozen three-way mixture."""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"
    MIXED = "mixed"


class Feed(StrEnum):
    """Information available to the consumer of a change."""

    EXPLICIT = "explicit"
    IMPLICIT = "implicit"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True)
class Case:
    """One matrix cell. A profile identifies one format per table."""

    scale: int
    profile: tuple[str, ...]
    rate: int
    operation: Operation
    feed: Feed


def profiles() -> tuple[tuple[str, ...], ...]:
    """Return all homogeneous choices and five cyclic rotations."""
    return tuple((fmt,) * len(TABLES) for fmt in FORMATS) + tuple(
        tuple(FORMATS[(i + offset) % len(FORMATS)] for i in range(len(TABLES)))
        for offset in range(len(FORMATS))
    )


def matrix() -> Iterator[Case]:
    """Enumerate mandatory cells, independent of runner capacity."""
    for scale, layout, rate, op, feed in product(
        (1, 10, 100), profiles(), RATES, Operation, Feed
    ):
        yield Case(scale, layout, rate, op, feed)


def _encode(*fields: str) -> bytes:
    parts = (field.encode("utf-8") for field in fields)
    return b"".join(len(part).to_bytes(8, "big") + part for part in parts)


def select(keys: tuple[str, ...], op: Operation, rate: int) -> tuple[str, ...]:
    """Select a nested, order-independent sample at the requested rate."""
    if (
        type(rate) is not int
        or rate not in RATES
        or len(set(keys)) != len(keys)
    ):
        raise ValueError("Invalid rate or duplicate GTFS key")
    population = "CALENDAR" if op == Operation.MODIFY else "ROUTES"

    def rank(key: str) -> tuple[bytes, str]:
        encoded = _encode("eskg-study-v1", population, op.value, key)
        return sha256(encoded).digest(), key

    return tuple(sorted(keys, key=rank)[: (len(keys) * rate + 50) // 100])


type Row = tuple[str, ...]
type Trip = tuple[str, str, str]
type Service = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Fixture:
    """Projection of three GTFS tables, with Monday as the service edit bit."""

    routes: tuple[str, ...]
    calendar: tuple[Service, ...]
    trips: tuple[Trip, ...]

    def validate(self) -> None:
        """Refuse ambiguous edits, missing dependencies and invalid service bits."""
        routes = set(self.routes)
        services = dict(self.calendar)
        trips = {t for t, _, _ in self.trips}
        if (
            len(routes) != len(self.routes)
            or len(services) != len(self.calendar)
            or len(trips) != len(self.trips)
            or any(bit not in {"0", "1"} for bit in services.values())
            or any(not key for key in routes | services.keys() | trips)
            or any(
                r not in routes or s not in services for _, r, s in self.trips
            )
        ):
            raise ValueError("Invalid GTFS projection")

    def rows(self) -> frozenset[Row]:
        """Retain table identity, all primary keys and edit columns."""
        return frozenset(
            [("ROUTES", key) for key in self.routes]
            + [("CALENDAR", *entry) for entry in self.calendar]
            + [("TRIPS", *entry) for entry in self.trips]
        )

    @classmethod
    def from_rows(cls, rows: frozenset[Row]) -> "Fixture":
        """Reassemble a complete projection, rejecting invalid or ambiguous rows."""
        fixture = cls(
            tuple(
                sorted(r[1] for r in rows if len(r) == 2 and r[0] == "ROUTES")
            ),
            tuple(
                sorted(
                    (r[1], r[2])
                    for r in rows
                    if len(r) == 3 and r[0] == "CALENDAR"
                )
            ),
            tuple(
                sorted(
                    (r[1], r[2], r[3])
                    for r in rows
                    if len(r) == 4 and r[0] == "TRIPS"
                )
            ),
        )
        fixture.validate()
        if fixture.rows() != rows:
            raise ValueError("Unknown GTFS record")
        return fixture


@dataclass(frozen=True, slots=True)
class Change:
    """Precomputed expected state and signed row differences."""

    after: Fixture
    events: tuple[tuple[int, Row], ...]
    selected: int
    degenerate: bool

    def partial(self, base: Fixture) -> Fixture:
        """Accept reported upserts but defer implicit deletions to a checkpoint."""
        return _upsert(
            base.rows(), tuple(row for sign, row in self.events if sign == 1)
        )


def _toggle(bit: str) -> str:
    return "1" if bit == "0" else "0"


def _successor(
    base: Fixture, op: Operation, selected: tuple[str, ...]
) -> Fixture:
    if op == Operation.MODIFY:
        changed = set(selected)
        return Fixture(
            base.routes,
            tuple(
                (key, _toggle(bit) if key in changed else bit)
                for key, bit in base.calendar
            ),
            base.trips,
        )
    if op == Operation.MIXED:
        clones: set[str] = set(selected[::3])
        updates: set[str] = set(selected[1::3])
        deleted: set[str] = set(selected[2::3])
    else:
        clones = set(selected) if op == Operation.CREATE else set()
        updates = set()
        deleted = set(selected) if op == Operation.DELETE else set()

    retained = tuple(t for t in base.trips if t[1] not in deleted)
    touched = {s for _, r, s in retained if r in updates}
    shared = touched & {s for _, r, s in retained if r not in updates}
    if updates - {r for _, r, _ in retained}:
        raise ValueError("Selected update has no services")
    relink = {s: f"eskg-copy:{s}" for s in shared}
    trips = [
        (t, r, relink.get(s, s) if r in updates else s) for t, r, s in retained
    ]
    trips.extend(
        (f"eskg-copy:{t}", f"eskg-copy:{r}", s)
        for t, r, s in retained
        if r in clones
    )
    used = {s for _, _, s in trips}
    removed = {s for _, r, s in base.trips if r in deleted} - used
    replaced = removed | (touched - shared)
    calendar = [(s, bit) for s, bit in base.calendar if s not in replaced]
    calendar.extend(
        (relink.get(s, s), _toggle(bit))
        for s, bit in base.calendar
        if s in touched
    )
    routes = (set(base.routes) - deleted) | {f"eskg-copy:{r}" for r in clones}
    return Fixture(
        tuple(sorted(routes)), tuple(sorted(calendar)), tuple(sorted(trips))
    )


def edits(
    base: Fixture, op: Operation, rate: int, *, minimum_one: bool = False
) -> Change:
    """Freeze a successor and event trace against an unchanged pre-state."""
    base.validate()
    if any(row[1].startswith("eskg-copy:") for row in base.rows()):
        raise ValueError("Reserved GTFS clone ID")
    keys = tuple(dict(base.calendar)) if op == Operation.MODIFY else base.routes
    selected = select(keys, op, rate)
    if minimum_one and rate and keys and not selected:
        selected = select(keys, op, 100)[:1]
    after = _successor(base, op, selected) if selected else base
    after.validate()
    old, new = base.rows(), after.rows()
    events = tuple((-1, row) for row in sorted(old - new)) + tuple(
        (1, row) for row in sorted(new - old)
    )
    return Change(
        after,
        events,
        len(selected),
        op == Operation.MIXED and len(selected) < 3,
    )


@dataclass(frozen=True, slots=True)
class SignedInput:
    """Explicit delivery has no complete future projection."""

    events: tuple[tuple[int, Row], ...]


@dataclass(frozen=True, slots=True)
class PartialInput:
    """Only positive upserts are visible until the complete checkpoint."""

    upserts: tuple[Row, ...]
    checkpoint: Fixture


@dataclass(frozen=True, slots=True)
class Replay:
    """Preserve the pre-checkpoint state even after full reconciliation."""

    intermediate: frozenset[Row] | None
    final: Fixture


def delivery(case: Change, feed: Feed) -> SignedInput | PartialInput | Fixture:
    """Prepare only the information the corresponding feed supplies."""
    if feed == Feed.EXPLICIT:
        return SignedInput(case.events)
    if feed == Feed.PARTIAL:
        return PartialInput(
            tuple(row for sign, row in case.events if sign == 1), case.after
        )
    return case.after


def _upsert(before: frozenset[Row], upserts: tuple[Row, ...]) -> Fixture:
    present = {(row[0], row[1]): row for row in before}
    for row in upserts:
        present[(row[0], row[1])] = row
    return Fixture.from_rows(frozenset(present.values()))


def apply_delivery(
    base: Fixture, data: SignedInput | PartialInput | Fixture
) -> Replay:
    """Replay the supplied data without a reference answer."""
    before = base.rows()
    if isinstance(data, SignedInput):
        state = set(before)
        for sign, row in data.events:
            if sign == -1 and row in state:
                state.remove(row)
            elif sign == 1 and row not in state:
                state.add(row)
            else:
                raise ValueError("Invalid event")
        return Replay(None, Fixture.from_rows(frozenset(state)))

    intermediate = None
    if isinstance(data, PartialInput):
        intermediate = _upsert(before, data.upserts).rows()
        before = intermediate
        checkpoint = data.checkpoint
    else:
        checkpoint = data
    current = {(row[0], row[1]): row for row in before}
    complete = {(row[0], row[1]): row for row in checkpoint.rows()}
    for key in current.keys() - complete.keys():
        del current[key]
    for key, value in complete.items():
        if current.get(key) != value:
            current[key] = value
    return Replay(intermediate, Fixture.from_rows(frozenset(current.values())))


def verify_delivery(
    base: Fixture, case: Change, feed: Feed, observed: Replay
) -> None:
    """Check both cuts independently of the upsert and checkpoint algorithms."""
    expected = case.after.rows()
    if feed == Feed.PARTIAL:
        retained = {row[:2] for row in expected}
        deferred = frozenset(
            row for row in base.rows() if row[:2] not in retained
        )
        if observed.intermediate != expected | deferred:
            raise ValueError("Partial pre-checkpoint state differs")
    elif observed.intermediate is not None:
        raise ValueError("Unexpected intermediate state")
    if observed.final.rows() != expected:
        raise ValueError("Replayed changes diverged from complete GTFS state")


def reconcile(base: Fixture, case: Change, feed: Feed) -> Fixture:
    """Replay one contract and verify every observable cut."""
    observed = apply_delivery(base, delivery(case, feed))
    verify_delivery(base, case, feed, observed)
    return observed.final
