"""Offline benchmark boundary. Only trusted evaluator code constructs admissions.

An admission binds one reviewed, sanitized passage to one frozen stage. The
runner never sees source paths, raw inventories or a list of rejected records.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, auto


def _instant(value: datetime | None) -> datetime | None:
    """Compare instants in UTC and reject skipped local times, including DST gaps."""
    if value is None or value.utcoffset() is None:
        return None
    try:
        instant = value.astimezone(UTC)
        if instant.astimezone(value.tzinfo) != value:
            return None
    except (OverflowError, ValueError):
        return None
    return instant


class Mode(Enum):
    ORIGINAL = auto()
    ENRICHED = auto()


class Material(Enum):
    DOCUMENT = auto()
    ATTRIBUTION = auto()
    AUTHORITY = auto()
    WITHHELD = auto()


@dataclass(frozen=True)
class Scope:
    tenant: str
    principal: str
    cabinet: str
    proceeding: str
    stage: str
    cutoff: datetime
    mode: Mode


@dataclass(frozen=True)
class Admission:
    scope: Scope
    key: str
    digest: str
    kind: Material
    available: datetime | None
    access_proof: str
    approved_by: str
    attribution: str = ""
    version: str = ""
    applicable_until: datetime | None = None

    def eligible(self, scope: Scope) -> bool:
        """Check dates at instant precision. Date-only records need explicit review."""
        cutoff = _instant(scope.cutoff)
        if (
            scope != self.scope
            or cutoff is None
            or cutoff != _instant(self.scope.cutoff)
        ):
            return False
        required = (
            scope.tenant,
            scope.principal,
            scope.cabinet,
            scope.proceeding,
            scope.stage,
            self.key,
            self.access_proof,
            self.approved_by,
        )
        if not all(token.strip() for token in required) or scope.mode not in (
            Mode.ORIGINAL,
            Mode.ENRICHED,
        ):
            return False
        available = _instant(self.available)
        if available is None or available > cutoff:
            return False
        if self.applicable_until is not None:
            until = _instant(self.applicable_until)
            if until is None or until <= cutoff:
                return False
        if self.kind is Material.ATTRIBUTION:
            return scope.mode is Mode.ENRICHED and bool(
                self.attribution.strip()
            )
        if self.attribution:
            return False
        if self.kind is Material.AUTHORITY:
            return bool(self.version.strip())
        return self.kind is Material.DOCUMENT


@dataclass(frozen=True, repr=False)
class Passage:
    kind: Material
    text: str
    attribution: str
    version: str


def read_passage(
    scope: Scope,
    entry: Admission,
    authorize: Callable[[Scope, str], bool],
    read: Callable[[str], bytes],
) -> Passage:
    """Check current access on both sides of any cache or storage read."""
    if not entry.eligible(scope) or not authorize(scope, entry.key):
        raise PermissionError
    try:
        payload = read(entry.key)
        if hashlib.sha256(payload).hexdigest() != entry.digest:
            raise PermissionError
        text = payload.decode()
    except (OSError, UnicodeError, LookupError):
        raise PermissionError from None
    if not authorize(scope, entry.key):
        raise PermissionError
    return Passage(entry.kind, text, entry.attribution, entry.version)


@dataclass(frozen=True, repr=False)
class Packet:
    """Bind the complete ordered allowlist to an independently stored evaluator pin.

    Withheld content and raw references are never part of a runnable packet.
    Recheck even the first permission after opening the last derivative.
    """

    scope: Scope
    entries: tuple[Admission, ...]

    def digest(self) -> str:
        """Freeze only eligible, distinct sources for one stage, cabinet and mode."""
        if not 1 <= len(self.entries) <= 256:
            raise PermissionError
        scope = self.scope
        stamp = (
            scope.tenant,
            scope.principal,
            scope.cabinet,
            scope.proceeding,
            scope.stage,
            scope.cutoff.isoformat(),
            scope.mode.name,
        )
        seen: set[str] = set()
        items: list[tuple[str, ...]] = []
        for item in self.entries:
            if (
                not item.eligible(scope)
                or item.available is None
                or item.key in seen
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", item.key)
                or not re.fullmatch(r"[a-f0-9]{64}", item.digest)
            ):
                raise PermissionError
            seen.add(item.key)
            items.append(
                (
                    item.key,
                    item.digest,
                    item.kind.name,
                    item.available.isoformat(),
                    item.access_proof,
                    item.approved_by,
                    item.attribution,
                    item.version,
                    item.applicable_until.isoformat()
                    if item.applicable_until
                    else "",
                )
            )
        encoded = json.dumps(
            ("replay.v1", stamp, items), separators=(",", ":")
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def open(
        self,
        expected: str,
        authorize: Callable[[Scope, str], bool],
        read: Callable[[str], bytes],
    ) -> tuple[Passage, ...]:
        """Resolve bounded UTF-8 passages, aborting the whole stage on any drift."""
        if self.digest() != expected:
            raise PermissionError
        items: list[Passage] = []
        for entry in self.entries:
            part = read_passage(self.scope, entry, authorize, read)
            if (
                not part.text.strip()
                or len(part.text) > 2048
                or any(
                    not c.isprintable() and c not in "\n\t\u00a0\u202f"
                    for c in part.text
                )
            ):
                raise PermissionError
            items.append(part)
        if not all(authorize(self.scope, entry.key) for entry in self.entries):
            raise PermissionError
        return tuple(items)


@dataclass(frozen=True)
class Findings:
    """Counts from a signed human review. Omitted unavailable issues stay separate."""

    eligible: int
    recovered: int
    unavailable: int
    discovered: int
    validated: int
    invalid: int
    supported: int
    reviewed: int
    required: int
    present: int
    lost: int
    leaked: int


@dataclass(frozen=True)
class Measures:
    recall: float | None
    precision: float | None
    coverage: float | None
    passed: bool


def _ratio(count: int, total: int) -> float | None:
    if count > total:
        raise ValueError("Invalid benchmark denominator")
    return count / total if total else None


def score_findings(record: Findings) -> Measures:
    """Apply the frozen quantitative gates, independently of editorial review."""
    if (
        any(
            type(n) is not int or n < 0
            for n in (
                record.eligible,
                record.recovered,
                record.unavailable,
                record.discovered,
                record.validated,
                record.invalid,
                record.supported,
                record.reviewed,
                record.required,
                record.present,
                record.lost,
                record.leaked,
            )
        )
        or record.validated > record.discovered
    ):
        raise ValueError("Invalid review counts")
    recall = _ratio(record.recovered, record.eligible)
    precision = _ratio(record.supported, record.reviewed)
    coverage = _ratio(record.present, record.required)
    passed = (
        not (record.invalid or record.lost or record.leaked)
        and record.validated == record.discovered
        and recall is not None
        and recall >= 0.9
        and precision == 1
        and coverage is not None
        and coverage >= 0.75
    )
    return Measures(recall, precision, coverage, passed)
