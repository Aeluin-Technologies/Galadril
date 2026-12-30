"""Simultaneous one-sided certificates for paired, bounded improvements."""

from dataclasses import dataclass
from math import exp, fsum, log, log1p

from amarth.reassessment.authority import (
    Scope,
    require_digest,
    require_exact_type,
    require_identifier,
)

type Gain = tuple[float, float]
_BETS = tuple(2.0**-k for k in range(1, 9))


@dataclass(frozen=True, slots=True)
class Method:
    """Registered analysis and maximum incremental units charged for it."""

    name: str
    cost: int

    def __post_init__(self) -> None:
        require_identifier(self.name)
        require_exact_type(self.cost, int)
        if not 0 <= self.cost < 2**31:
            raise ValueError("Invalid resource charge")


@dataclass(frozen=True, slots=True)
class Observation:
    """One independent calibration environment in the registered method order.

    Gains compare standalone with the complete alternative rule including
    fallback. They are effect-loss and auxiliary proper-score reductions.
    Both strata indicators must be determined without observing the grade.
    """

    snapshot: str
    supported: bool
    gains: tuple[Gain, ...]
    shifted_schema: bool = False

    def __post_init__(self) -> None:
        require_digest(self.snapshot)
        require_exact_type(self.supported, bool)
        require_exact_type(self.shifted_schema, bool)
        require_exact_type(self.gains, tuple)
        for pair in self.gains:
            require_exact_type(pair, tuple)
            if len(pair) != 2 or any(
                type(g) is not float or not -1 <= g <= 1 for g in pair
            ):
                raise ValueError("Expected bounded paired gains")


def _bound(gains: tuple[float, ...], critical: float) -> float:
    """Invert a fixed mixture of nonnegative bets. Zero means no certificate."""

    def rejects(margin: float) -> bool:
        logs = [
            fsum(log1p(bet * (d - margin) / (1 + margin)) for d in gains)
            for bet in _BETS
        ]
        peak = max(logs)
        value = peak + log(fsum(exp(v - peak) for v in logs) / len(logs))
        return value > critical

    if not gains or not rejects(0.0):
        return 0.0
    low, high = 0.0, 1.0
    for _ in range(24):
        middle = (low + high) / 2
        if rejects(middle):
            low = middle
        else:
            high = middle
    return low


@dataclass(frozen=True, slots=True)
class Certificate:
    """Positive margins are simultaneous lower bounds under the sampling law."""

    supported: bool
    shifted_schema: bool
    method: Method
    count: int
    effect: float
    auxiliary: float


@dataclass(frozen=True, slots=True)
class Calibration:
    """Trusted in-memory output of calibrate, never a caller-provided payload.

    Domain commits to the source law, estimand assumptions, implementation,
    baseline and costs. The caller must invalidate it on material drift.
    """

    tenant: str
    estimand: str
    domain: str
    baseline: Method
    snapshots: frozenset[str]
    certificates: tuple[Certificate, ...]

    def choose(
        self,
        scope: Scope,
        domain: str,
        initial: Method,
        budget: int,
        *,
        supported: bool,
        shifted_schema: bool,
    ) -> Method | None:
        """Choose the largest certified effect gain per affordable unit.

        A tie favors lower cost then lexical order. The selected rule is
        never replaced by a runner-up after a refusal or a failed check.
        """
        require_digest(domain)
        require_exact_type(budget, int)
        if budget < 0:
            raise ValueError("Negative budget")
        if (
            scope.tenant != self.tenant
            or scope.estimand != self.estimand
            or initial != self.baseline
            or domain != self.domain
            or scope.snapshot in self.snapshots
        ):
            return None
        candidates = self._eligible(supported, shifted_schema, budget)
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda item: (
                -item.effect / item.method.cost,
                item.method.cost,
                item.method.name,
            ),
        ).method

    def _eligible(
        self, supported: bool, shifted_schema: bool, budget: int
    ) -> list[Certificate]:
        """Keep affordable certificates positive on both endpoints."""
        return [
            item
            for item in self.certificates
            if item.supported == supported
            and item.shifted_schema == shifted_schema
            and item.method.cost <= budget
            and item.effect > 0
            and item.auxiliary > 0
        ]


def calibrate(
    scope: Scope,
    domain: str,
    baseline: Method,
    methods: tuple[Method, ...],
    observations: tuple[Observation, ...],
) -> Calibration:
    """Certify fixed rules on disjoint IID environments at family risk .05.

    Conditional on stratum membership the environment gains must remain
    independent with the target mean. No adaptively constructed candidate,
    repeated source, imputed grade or response-dependent stratum is allowed.
    The union bound covers both endpoints and all four strata, even empty
    strata. Dependence between candidates on one environment is allowed.

    Raises:
        ValueError: Invalid, incomplete or duplicate calibration entries.
    """
    require_exact_type(scope, Scope)
    require_digest(domain)
    require_exact_type(baseline, Method)
    require_exact_type(methods, tuple)
    require_exact_type(observations, tuple)
    if not 1 <= len(methods) <= 64 or not observations or baseline.cost:
        raise ValueError("Invalid calibration design")
    _validate_methods(methods, baseline)
    snapshots = _validate_observations(observations, methods)
    critical = log(8 * len(methods) / 0.05)
    entries = _certificates(methods, observations, critical)
    return Calibration(
        scope.tenant,
        scope.estimand,
        domain,
        baseline,
        snapshots,
        tuple(entries),
    )


def _validate_methods(methods: tuple[Method, ...], baseline: Method) -> None:
    """Check registered costs and identities before inspecting observations."""
    for method in methods:
        require_exact_type(method, Method)
        if not method.cost:
            raise ValueError("Supplement requires a positive cost")
    if len({m.name for m in (*methods, baseline)}) != len(methods) + 1:
        raise ValueError("Duplicate method")


def _validate_observations(
    observations: tuple[Observation, ...], methods: tuple[Method, ...]
) -> frozenset[str]:
    """Require complete pairs and one snapshot per calibration environment."""
    for obs in observations:
        require_exact_type(obs, Observation)
        if len(obs.gains) != len(methods):
            raise ValueError("Incomplete paired comparisons")
    snapshots = frozenset(obs.snapshot for obs in observations)
    if len(snapshots) != len(observations):
        raise ValueError("Repeated environment")
    return snapshots


def _certificates(
    methods: tuple[Method, ...],
    observations: tuple[Observation, ...],
    critical: float,
) -> list[Certificate]:
    """Process all four strata in the registered method order."""
    entries: list[Certificate] = []
    for supported in (False, True):
        for shifted in (False, True):
            rows = tuple(
                obs
                for obs in observations
                if obs.supported == supported and obs.shifted_schema == shifted
            )
            for i, method in enumerate(methods):
                entries.append(
                    Certificate(
                        supported,
                        shifted,
                        method,
                        len(rows),
                        _bound(
                            tuple(row.gains[i][0] for row in rows), critical
                        ),
                        _bound(
                            tuple(row.gains[i][1] for row in rows), critical
                        ),
                    )
                )
    return entries
