"""Offline benchmark boundary. Only trusted evaluator code constructs admissions.

An admission binds one reviewed, sanitized passage to one frozen stage. The
runner never sees source paths, raw inventories or a list of rejected records.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto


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
        if scope != self.scope or scope.cutoff.utcoffset() is None:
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
        if (
            self.available is None
            or self.available.utcoffset() is None
            or self.available > scope.cutoff
        ):
            return False
        until = self.applicable_until
        if until is not None and (
            until.utcoffset() is None or until <= scope.cutoff
        ):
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


@dataclass(frozen=True)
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
