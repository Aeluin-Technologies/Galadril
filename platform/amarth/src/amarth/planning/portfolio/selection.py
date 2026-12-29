"""Prospective discovery method selection without access to fitted outputs."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from typing import Annotated, Literal, Self

from amarth.discovery.constraint import StaticDesign
from amarth.discovery.regimes import RegimeDesign
from amarth.discovery.temporal import Design
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

type Profile = StaticDesign | Design | RegimeDesign
type Method = Literal["pc", "ges", "fci", "pcmci+", "lpcmci", "rpcmci"]
type Evidence = Literal[
    "cpdag",
    "pag",
    "bic",
    "separators",
    "lagged",
    "dynamic_pag",
    "regime_lag_one",
]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Price = Annotated[int, Field(ge=1, le=2**63 - 1)]

_CAPABILITIES: dict[Method, frozenset[Evidence]] = {
    "pc": frozenset(("cpdag", "separators")),
    "ges": frozenset(("cpdag", "bic")),
    "fci": frozenset(("pag",)),
    "pcmci+": frozenset(("lagged", "separators")),
    "lpcmci": frozenset(("lagged", "dynamic_pag")),
    "rpcmci": frozenset(("regime_lag_one",)),
}


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )


class Goal(_Contract):
    """Value one evidence product once, regardless of provider count."""

    evidence: Evidence
    value: int = Field(ge=1, le=1_000_000)
    required: bool = False


class Mission(_Contract):
    """Register priorities, authorized options and prices before any fit.

    The base method supplies a validated profile. Only the priced methods
    may be proposed. The host must independently verify the protocol,
    selection, assumptions and sampling unit count at the current revision.
    """

    profile: Literal["discovery_portfolio_v1"]
    protocol_sha256: Digest
    projection_sha256: Digest
    design: Profile
    samples: int = Field(ge=0, le=2**63 - 1)
    goals: tuple[Goal, ...] = Field(min_length=1, max_length=7)
    prices: tuple[tuple[Method, Price], ...] = Field(min_length=1, max_length=6)
    available: int = Field(ge=0, le=2**63 - 1)
    max_calls: int = Field(ge=0, le=6)

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Reject conflicting prices and double-valued goals."""
        if len(dict(self.prices)) != len(self.prices) or len(
            {g.evidence for g in self.goals}
        ) != len(self.goals):
            raise ValueError("Duplicate method or evidence goal")
        return self

    def digest(self) -> str:
        """Commit to the entire validated registration in declared order."""
        checked = Mission.model_validate(self, strict=True)
        return sha256(checked.model_dump_json().encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Portfolio:
    """One feasible set of designs and the evidence it cannot provide."""

    methods: tuple[Method, ...]
    designs: tuple[Profile, ...]
    value: int
    cost: int
    unmet: tuple[Evidence, ...]


@dataclass(frozen=True, slots=True)
class Decision:
    """Preserve all ties and excluded methods for independent review."""

    mission: Mission
    reason: Literal[
        "sample_count",
        "required_evidence_unavailable",
        "no_relevant_evidence",
        "budget",
        "tied",
        "unique",
    ]
    inadmissible: tuple[Method, ...] = ()
    options: tuple[Portfolio, ...] = ()

    @property
    def selected(self) -> Portfolio | None:
        """A unique proposal grants no permission to run or publish."""
        return self.options[0] if len(self.options) == 1 else None


def _admit(profile: Profile, method: Method) -> Profile | None:
    # Only the method may vary. Reapply the provider's own acceptance
    # criteria, including latent-confounding and stationarity constraints.
    if isinstance(profile, RegimeDesign):
        return profile if method == "rpcmci" else None
    try:
        if isinstance(profile, StaticDesign):
            return StaticDesign.model_validate(
                profile.model_copy(update={"method": method})
            )
        return Design.model_validate(
            profile.model_copy(update={"method": method})
        )
    except ValidationError:
        return None


def _evaluate(
    mission: Mission,
    methods: tuple[Method, ...],
    admitted: dict[Method, Profile],
) -> Portfolio | None:
    prices = dict(mission.prices)
    cost = sum(prices[m] for m in methods)
    if cost > mission.available:
        return None

    provided = {e for m in methods for e in _CAPABILITIES[m]}
    missing = tuple(g for g in mission.goals if g.evidence not in provided)
    value = sum(g.value for g in mission.goals if g.evidence in provided)
    if not value or any(g.required for g in missing):
        return None
    return Portfolio(
        methods,
        tuple(admitted[m] for m in methods),
        value,
        cost,
        tuple(g.evidence for g in missing),
    )


def _options(
    mission: Mission, admitted: dict[Method, Profile]
) -> tuple[Portfolio, ...]:
    feasible: list[Portfolio] = []
    for width in range(1, min(mission.max_calls, len(admitted)) + 1):
        for methods in combinations(admitted, width):
            if (option := _evaluate(mission, methods, admitted)) is not None:
                feasible.append(option)
    if not feasible:
        return ()
    best = max((p.value, -p.cost) for p in feasible)
    return tuple(p for p in feasible if (p.value, -p.cost) == best)


def review_methods(mission: Mission, expected_digest: str) -> Decision:
    """Propose method-specific designs under predeclared scientific priorities.

    The caller authenticates the expected digest independently and rechecks
    live permits before use. Data shape, rank, cadence and convergence remain
    provider checks. Never merge graph families or vote on edge directions.

    Raises:
        ValueError: Malformed mission or mismatch with the approved digest.
    """
    checked = Mission.model_validate(mission, strict=True)
    if checked.digest() != expected_digest:
        raise ValueError("Unbound discovery mission")
    maximum = 512 if isinstance(checked.design, RegimeDesign) else 4096
    if not 256 <= checked.samples <= maximum:
        return Decision(checked, "sample_count")
    offered = sorted(dict(checked.prices))
    admitted: dict[Method, Profile] = {
        m: d for m in offered if (d := _admit(checked.design, m)) is not None
    }
    excluded: tuple[Method, ...] = tuple(
        m for m in offered if m not in admitted
    )
    available = {e for m in admitted for e in _CAPABILITIES[m]}
    if any(g.required and g.evidence not in available for g in checked.goals):
        return Decision(checked, "required_evidence_unavailable", excluded)
    if not any(g.evidence in available for g in checked.goals):
        return Decision(checked, "no_relevant_evidence", excluded)
    options = _options(checked, admitted)
    if not options:
        return Decision(checked, "budget", excluded)
    return Decision(
        checked, "unique" if len(options) == 1 else "tied", excluded, options
    )
