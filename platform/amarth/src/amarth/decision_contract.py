"""Scientific ports for an immutable, externally recorded intervention."""

from typing import Annotated, Literal, Protocol, Self

from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator

from amarth.intervention import Contract, Key, Name, Scalar

type Arm = Literal["chosen", "reference"]
type Probability = Annotated[StrictFloat, Field(ge=0, le=1)]
type Count = Annotated[StrictInt, Field(ge=0, le=128)]
type Depth = Annotated[StrictInt, Field(ge=0, le=12)]
type Version = Annotated[str, Field(min_length=1, max_length=64)]
type Labels = Annotated[tuple[Name, ...], Field(max_length=32)]

RANDOMIZATION = (
    "random_assignment",
    "no_interference",
    "consistency",
    "positive_support",
)


class DecisionProtocol(Contract):
    """Prespecify the contrast, scale, support and scientific implementation."""

    indicator: Name
    population: Name
    nodes: Annotated[tuple[Key, ...], Field(min_length=1, max_length=8)]
    objective: Literal["min", "max"]
    threshold: Scalar
    horizon_ms: Annotated[StrictInt, Field(ge=1, le=31536000000)]
    grace_ms: Annotated[StrictInt, Field(ge=0, le=31536000000)]
    design: Literal["randomized", "observational"]
    assumptions: Labels
    cost_weight: Annotated[Scalar, Field(ge=0)]
    method: Name
    method_version: Version

    @model_validator(mode="after")
    def design_declared(self) -> Self:
        """A randomized label alone cannot identify an intervention."""
        if len(set(self.nodes)) != len(self.nodes) or len(
            set(self.assumptions)
        ) != len(self.assumptions):
            raise ValueError("Repeated design term")
        if self.design == "randomized" and not set(RANDOMIZATION).issubset(
            self.assumptions
        ):
            raise ValueError("Missing assignment assumptions")
        return self

    def success(self, value: float) -> bool:
        """Include equality at the preregistered threshold."""
        return (
            value <= self.threshold
            if self.objective == "min"
            else value >= self.threshold
        )


class Observation(Contract):
    """One independent unit with its pre-intervention stratum and assignment law."""

    unit: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    node: Key
    context: Name
    arm: Arm
    at_ms: Annotated[StrictInt, Field(gt=0, le=2**53 - 1)]
    value: Scalar | None
    propensity: Probability | None
    late: StrictBool = False


class Forecast(Contract):
    """A pinned forecast, never substituted for a missing measurement."""

    node: Key
    depth: Depth
    candidate: Name
    mean: Scalar
    probability: Probability | None
    cost: Annotated[Scalar, Field(ge=0)]
    origin: Literal["validation", "search"]


class MethodContract(Contract):
    """Describe the scientific operations deployed behind a versioned port."""

    name: Name
    version: Version
    capabilities: Labels
    requirements: Labels
    assumptions: Labels
    evaluation: Labels
    learning: Labels
    revision: Labels


class Calibration(Contract):
    """Binary prediction compared with independent, observed successes."""

    forecast: Probability
    frequency: Probability
    brier: Probability
    lower: Probability
    upper: Probability
    miscalibrated: StrictBool


class Prediction(Contract):
    """Factual diagnostics conditional on receiving a timely response."""

    node: Key
    depth: Depth
    arm: Arm
    count: Count
    mean: float
    forecast: float
    bias: float
    mae: float
    rmse: float
    frequency: Probability
    calibration: Calibration | None


class Rule(Contract):
    """A proposed decision conditional on known pre-treatment attributes."""

    node: Key
    context: Name
    arm: Arm
    effect: float


class ExperimentDesign(Contract):
    """Proposed randomized replication, with an estimability floor, not power."""

    design: Literal["randomized"] = "randomized"
    assumptions: Labels = RANDOMIZATION
    minimum_per_arm: Literal[2] = 2
    propensity: Probability = 0.5
    gaps: Labels


class Correction(Contract):
    """Refit the node-arm location and optionally its success model."""

    node: Key
    arm: Arm
    mean: float
    probability: Probability | None


class Revision(Contract):
    """A reviewable candidate. Its lineage and issue time belong to the enclosing report."""

    version: Literal[1] = 1
    method: Name
    method_version: Version
    rules: Annotated[tuple[Rule, ...], Field(min_length=1, max_length=32)]
    corrections: Annotated[tuple[Correction, ...], Field(max_length=16)]


class Effect(Contract):
    """Randomized contrast and net utility difference in a single stratum."""

    node: Key
    context: Name
    count: Count
    chosen: float
    reference: float
    effect: float
    se: float
    gain: float
    preferred: Arm


class Policy(Contract):
    """Cost-adjusted policy value and paired gain over the executed policy."""

    name: Name
    value: float
    gain: float
    se: float
    regret: float


class Evaluation(Contract):
    """Versioned evidence. Null estimates are deliberate abstentions."""

    method: MethodContract
    stage: Literal["learning", "validation"]
    status: Literal["estimated", "abstained"]
    reasons: Labels
    count: Count
    missing: Count
    late: Count
    predictions: Annotated[tuple[Prediction, ...], Field(max_length=16)]
    failures: Labels
    effects: Annotated[tuple[Effect, ...], Field(max_length=32)] = ()
    effect: float | None = None
    se: float | None = None
    policies: Annotated[tuple[Policy, ...], Field(max_length=16)] = ()
    voi: float | None = None
    proposal: Revision | None = None
    revisions: Labels
    review: Literal[
        "pending", "abstained", "improved", "inconclusive", "degraded"
    ]
    mae_gain: float | None = None
    brier_gain: float | None = None
    mechanism_gain: float | None = None
    experiment: ExperimentDesign | None = None


class DecisionMethod(Protocol):
    """A trusted deployment extension receives only its designated cohort."""

    @property
    def contract(self) -> MethodContract: ...

    def supports(self, protocol: DecisionProtocol) -> bool:
        """Return whether this declared design is supported."""
        ...

    def evaluate(
        self,
        protocol: DecisionProtocol,
        forecasts: tuple[Forecast, ...],
        candidate: str,
        fraction: float,
        samples: tuple[Observation, ...],
        revision: Revision | None,
    ) -> Evaluation:
        """Assess one cohort without publishing or actuating the proposal."""
        ...
