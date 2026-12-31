"""Read the standalone analysis first and review it at most once."""

from abc import abstractmethod
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from typing import Protocol

from amarth.reassessment.authority import (
    Action,
    Authority,
    Evidence,
    Scope,
    authorize,
    require_digest,
    require_exact_type,
    validate_evidence,
)
from amarth.reassessment.calibration import Calibration, Method


@dataclass(frozen=True, slots=True)
class Analysis:
    """Immutable conditional estimate, or an explicit absence of support.

    A comparable interval must be prespecified for this selection procedure.
    The optional measurement digest identifies the outcome-blind measurement
    rule and inputs. It cannot certify that the rule is correct.
    """

    evidence: Evidence
    point: float | None
    interval: tuple[float, float] | None
    shifted_schema: bool = False
    measurement: str | None = None

    def __post_init__(self) -> None:
        require_exact_type(self.evidence, Evidence)
        require_exact_type(self.shifted_schema, bool)
        if self.measurement is not None:
            require_digest(self.measurement)
        if self.point is not None:
            require_exact_type(self.point, float)
            if not isfinite(self.point):
                raise ValueError("Nonfinite estimate")
        self._validate_interval()

    def _validate_interval(self) -> None:
        """Only finite bounds enclosing an available point are comparable."""
        if self.interval is not None:
            require_exact_type(self.interval, tuple)
            if (
                len(self.interval) != 2
                or self.point is None
                or any(
                    type(x) is not float or not isfinite(x)
                    for x in self.interval
                )
                or not self.interval[0] <= self.point <= self.interval[1]
            ):
                raise ValueError("Missing or invalid uncertainty interval")


class Basis(Enum):
    """Result of the upstream comparison of provenance and assumptions."""

    COMPARABLE = "comparable"
    REVISED_MEASUREMENT = "revised_measurement"
    DISPUTED = "disputed"


class Source(Protocol):
    """Trusted, scoped scientific adapter. Denial must never be inferred away."""

    @abstractmethod
    def admissible(self, scope: Scope, method: Method) -> bool:
        """Check the method's scientific assumptions independently of rank."""

    @abstractmethod
    def analyze(self, scope: Scope, method: Method) -> Analysis:
        """Run or retrieve this one analysis from the authorized snapshot."""

    @abstractmethod
    def examine(self, initial: Analysis, review: Analysis) -> Basis:
        """Verify validity, data alignment and any proposed measurement repair."""

    @abstractmethod
    def independent(self, first: Evidence, second: Evidence) -> bool:
        """Require a separately substantiated independence assessment."""

    @abstractmethod
    def withdrawn(self, evidence: Evidence) -> bool:
        """Check for revoked scientific premises in the current revision."""


class Disposition(Enum):
    """Trace states are scientific dispositions, never causal proof."""

    RETAINED = "retained"
    AGREEMENT = "agreement"
    CORROBORATED = "corroborated"
    COMPLETED = "completed"
    REVISED = "revised"
    DISPUTED = "disputed"
    INVALIDATED = "invalidated"


@dataclass(frozen=True, slots=True)
class Investigation:
    """Reviewable history for an authorized caller, not a publication token."""

    initial: Analysis
    review: Analysis | None
    final: Analysis | None
    disposition: Disposition
    basis: Basis | None
    charged: int

    @property
    def corroborated(self) -> bool:
        """Whether independent, compatible intervals support one direction."""
        return self.disposition is Disposition.CORROBORATED


def _compare(
    initial: Analysis,
    review: Analysis,
    basis: Basis,
    disjoint: bool,
    source: Source,
) -> tuple[Analysis | None, Disposition]:
    if (
        basis is Basis.DISPUTED
        or initial.shifted_schema != review.shifted_schema
    ):
        return None, Disposition.DISPUTED
    if review.point is None:
        return initial, Disposition.RETAINED
    if initial.point is None:
        return review, Disposition.COMPLETED
    a, b = initial.interval, review.interval
    if a is not None and b is not None:
        if max(a[0], b[0]) > min(a[1], b[1]):
            return None, Disposition.DISPUTED
        directional = _same_direction(a, b)
        if _corroborates(disjoint, directional, basis, source, initial, review):
            return initial, Disposition.CORROBORATED
    return _compare_measurements(initial, review, basis)


def _same_direction(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """Require both intervals to exclude zero on the same side."""
    return (a[0] > 0 and b[0] > 0) or (a[1] < 0 and b[1] < 0)


def _corroborates(
    disjoint: bool,
    directional: bool,
    basis: Basis,
    source: Source,
    initial: Analysis,
    review: Analysis,
) -> bool:
    """Consult independent support only after all prerequisites pass."""
    return (
        disjoint
        and directional
        and basis is Basis.COMPARABLE
        and source.independent(initial.evidence, review.evidence) is True
    )


def _compare_measurements(
    initial: Analysis, review: Analysis, basis: Basis
) -> tuple[Analysis | None, Disposition]:
    """Distinguish a changed measurement from agreement on the same basis."""
    if (
        basis is Basis.REVISED_MEASUREMENT
        and review.measurement is not None
        and initial.measurement is not None
        and initial.measurement != review.measurement
    ):
        if initial.point == review.point:
            return review, Disposition.AGREEMENT
        return review, Disposition.REVISED
    if initial.point == review.point:
        return initial, Disposition.AGREEMENT
    return None, Disposition.DISPUTED


def _read(
    scope: Scope,
    method: Method,
    source: Source,
    authority: Authority,
    prior: tuple[Evidence, ...],
) -> tuple[Analysis, bool]:
    authorize(authority, scope, method.name, Action.READ)
    result = source.analyze(scope, method)
    require_exact_type(result, Analysis)
    return result, validate_evidence(scope, method.name, result.evidence, prior)


def investigate(
    scope: Scope,
    baseline: Method,
    source: Source,
    authority: Authority,
    calibration: Calibration | None,
    domain: str,
    budget: int,
) -> Investigation:
    """Run an eligible standalone method before deciding on any supplement.

    The domain and calibration must be pinned by the trusted composition
    root. Never interpret client fields as authority, calibration or proof.
    A denied read or release aborts the whole operation. Only the history
    is returned on scientific invalidation. The publisher must still fence
    the current authority and revision atomically at commit.

    Raises:
        PermissionError: Access or release was denied at any stage.
        ValueError: Invalid contract, baseline, analysis or lineage.
    """
    require_exact_type(baseline, Method)
    require_exact_type(budget, int)
    require_digest(domain)
    if baseline.cost or budget < 0:
        raise ValueError("Invalid budget or baseline")
    authorize(authority, scope, baseline.name, Action.READ)
    if source.admissible(scope, baseline) is not True:
        raise ValueError("Inadmissible standalone analysis")
    initial, _ = _read(scope, baseline, source, authority, ())
    candidate = None
    withdrawn = source.withdrawn(initial.evidence) is not False
    if calibration is not None and not withdrawn:
        candidate = calibration.choose(
            scope,
            domain,
            baseline,
            budget,
            supported=initial.point is not None,
            shifted_schema=initial.shifted_schema,
        )
    history = [(baseline, initial)]
    charged = 0
    review = None
    basis = None
    final: Analysis | None = initial
    state = Disposition.RETAINED
    if candidate is not None:
        authorize(authority, scope, candidate.name, Action.READ)
        if source.admissible(scope, candidate) is True:
            review, disjoint = _read(
                scope, candidate, source, authority, (initial.evidence,)
            )
            history.append((candidate, review))
            charged = candidate.cost
            basis = source.examine(initial, review)
            require_exact_type(basis, Basis)
            final, state = _compare(initial, review, basis, disjoint, source)

    final, state = _recheck_and_release(
        scope, history, source, authority, withdrawn, final, state
    )
    return Investigation(initial, review, final, state, basis, charged)


def _recheck_and_release(
    scope: Scope,
    history: list[tuple[Method, Analysis]],
    source: Source,
    authority: Authority,
    withdrawn: bool,
    final: Analysis | None,
    state: Disposition,
) -> tuple[Analysis | None, Disposition]:
    """Recheck every premise before requesting release of any result."""
    for method, result in history:
        authorize(authority, scope, method.name, Action.READ)
        if (
            source.withdrawn(result.evidence) is not False
            or withdrawn
            or source.admissible(scope, method) is not True
        ):
            final, state = None, Disposition.INVALIDATED
    for method, _ in history:
        authorize(authority, scope, method.name, Action.RELEASE)
    return final, state
