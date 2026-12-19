"""Contracts for ordered refinements of a single admitted observation set."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from statistics import fmean
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    RootModel,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

type Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z_0-9]{0,127}$")]
type Number = Annotated[FiniteFloat, Field(strict=True)]
type Metric = Annotated[Number, Field(ge=0)]
type Key = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
type Label = Annotated[StrictStr, Field(min_length=1, max_length=256)]
type Cell = (
    Label
    | StrictInt
    | Number
    | bool
    | Annotated[tuple[Label, ...], Field(min_length=1, max_length=32)]
)
type Row = Annotated[dict[Name, Cell], Field(min_length=1, max_length=64)]
type Kind = Literal["category", "relation", "time", "h3", "hierarchy", "grid"]
type ScalarOrVector = (
    Number
    | StrictBool
    | Label
    | Annotated[tuple[Number, ...], Field(min_length=1, max_length=1024)]
)


class Snapshot(
    RootModel[Annotated[tuple[Row, ...], Field(min_length=1, max_length=16384)]]
):
    """Flat observations, ordered as supplied. Missing selected fields fail closed."""


class Contract(BaseModel):
    """Reject unknown options and avoid echoing private inputs in diagnostics."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        allow_inf_nan=False,
    )


type Tick = Annotated[StrictInt, Field(ge=-(2**53 - 1), le=2**53 - 1)]


def _safe_result_scalar(value: object) -> object:
    """Reject integer precision loss before a union branch can convert to float."""
    if isinstance(value, (int, float)) and abs(value) > 2**53 - 1:
        raise ValueError("Result value exceeds the interoperable numeric range")
    return value


def _safe_result_name(value: object) -> object:
    """Keep table identifiers safe in dictionary and browser projections."""
    if value in ("__proto__", "prototype", "constructor"):
        raise ValueError("Reserved result identifier")
    return value


type ResultName = Annotated[Name, BeforeValidator(_safe_result_name)]
type ResultCell = Annotated[
    Tick | Number | StrictBool | Label, BeforeValidator(_safe_result_scalar)
]
type ResultRow = Annotated[
    dict[ResultName, ResultCell], Field(min_length=1, max_length=32)
]


def _consistent_rows(rows: tuple[ResultRow, ...]) -> tuple[ResultRow, ...]:
    """A table has one stable column schema within its own observation grain."""
    schema = {k: type(v) for k, v in rows[0].items()}
    if any({k: type(v) for k, v in row.items()} != schema for row in rows):
        raise ValueError("Inconsistent result columns")
    return rows


type Tables = Annotated[
    dict[
        ResultName,
        Annotated[
            tuple[ResultRow, ...],
            Field(min_length=1, max_length=512),
            AfterValidator(_consistent_rows),
        ],
    ],
    Field(min_length=1, max_length=16),
]


type Step = Annotated[StrictInt, Field(gt=0, le=2**53)]
type Probability = Annotated[Number, Field(gt=0, lt=1)]
type Curve = Annotated[tuple[Number, ...], Field(min_length=1, max_length=512)]


class ForecastRequest(Contract):
    """Use a regular horizon starting one step after each work item's last tick."""

    tick: Name
    step: Step
    horizon: Annotated[StrictInt, Field(ge=1, le=512)]


class Quantile(Contract):
    """A marginal predictive quantile across all lead times."""

    probability: Probability
    values: Curve


class Forecast(Contract):
    """Regular future point estimates with optional marginal distributions."""

    origin: Tick
    step: Step
    point: Curve
    quantiles: Annotated[tuple[Quantile, ...], Field(max_length=19)] = ()

    @property
    def ticks(self) -> tuple[int, ...]:
        """Return the future observation coordinates in the input epoch."""
        return tuple(
            self.origin + i * self.step for i in range(1, len(self.point) + 1)
        )

    @model_validator(mode="after")
    def aligned(self) -> Self:
        """Reject ambiguous quantiles and unrepresentable future timestamps."""
        if self.ticks[-1] >= 2**53:
            raise ValueError("Unsafe forecast tick")
        previous: Quantile | None = None
        for curve in self.quantiles:
            if len(curve.values) != len(self.point):
                raise ValueError("Unaligned quantile")
            if previous and (
                previous.probability >= curve.probability
                or any(
                    low > high
                    for low, high in zip(
                        previous.values, curve.values, strict=True
                    )
                )
            ):
                raise ValueError("Crossed quantiles")
            previous = curve
        return self

    def evaluate(self, observed: tuple[float, ...]) -> dict[str, float]:
        """Score aligned held-out observations. Coverage is descriptive."""
        if len(observed) != len(self.point) or any(
            isinstance(value, bool) or not isfinite(value) for value in observed
        ):
            raise ValueError("Invalid observations")
        scores = {
            "mae": fmean(
                abs(y - x) for y, x in zip(observed, self.point, strict=True)
            )
        }
        if self.quantiles:
            scores["pinball"] = fmean(
                (y - x) * (q.probability - (y < x))
                for q in self.quantiles
                for y, x in zip(observed, q.values, strict=True)
            )
        if len(self.quantiles) > 1:
            lo, hi = self.quantiles[0], self.quantiles[-1]
            scores["nominal_coverage"] = hi.probability - lo.probability
            scores["coverage"] = fmean(
                float(a <= y <= b)
                for a, y, b in zip(lo.values, observed, hi.values, strict=True)
            )
        if not all(isfinite(x) for x in scores.values()):
            raise ValueError("Invalid score")
        return scores


class Structure(Contract):
    """A named record of bounded scalar and vector fields."""

    fields: Annotated[
        dict[Name, ScalarOrVector], Field(min_length=1, max_length=32)
    ]


type Output = ScalarOrVector | Forecast | Structure
type Values = dict[Name, Output]


class ConfidenceInterval(Contract):
    """An estimator's confidence statement under its named sampling assumptions."""

    method: Label
    target: Name
    level: Probability
    lower: Number
    upper: Number
    samples: Annotated[StrictInt, Field(ge=1, le=16384)]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        """Require a finite, nonnegative width."""
        if self.lower > self.upper or not isfinite(self.upper - self.lower):
            raise ValueError("Invalid interval")
        return self


class Methods(Contract):
    """Installed implementation identifiers for audit, never model selectors."""

    refinement: Label
    evaluation: Label
    composition: Label
    uncertainty: Label


class Axis(Contract):
    """One nested grouping. Time uses integer UTC ticks and half-open windows."""

    kind: Kind
    field: Name
    longitude: Name | None = None
    resolution: Annotated[StrictInt, Field(ge=0, le=15)] | None = None
    width: Annotated[StrictInt, Field(gt=0, le=2**53)] | None = None
    stride: Annotated[StrictInt, Field(gt=0, le=2**53)] | None = None

    @model_validator(mode="after")
    def parameters(self) -> Self:
        """Forbid gaps, ignored parameters and excessively overlapping windows."""
        if (self.kind == "h3") != (self.resolution is not None) or (
            self.kind in {"h3", "grid"}
        ) != (self.longitude is not None):
            raise ValueError("Invalid spatial axis")
        if self.longitude == self.field or (self.kind in {"time", "grid"}) != (
            self.width is not None
        ):
            raise ValueError("Invalid axis extent")
        if self.stride is not None and (
            self.kind != "time"
            or self.width is None
            or not self.stride <= self.width <= 16 * self.stride
        ):
            raise ValueError("Invalid window stride")
        return self


class Policy(Contract):
    """Split at or above any configured diagnostic. Collapse sparse sibling sets."""

    heterogeneity: Metric | None = None
    uncertainty: Metric | None = None
    loss: Metric | None = None
    interval_width: Metric | None = None
    min_samples: Annotated[StrictInt, Field(ge=1, le=16384)] = 1

    def relevant(self, estimate: "Estimate") -> bool:
        """Require model support for each requested diagnostic."""
        comparisons: list[bool] = []
        interval = estimate.statistical
        for threshold, score in (
            (
                self.interval_width,
                interval.upper - interval.lower if interval else None,
            ),
            (self.heterogeneity, estimate.heterogeneity),
            (self.uncertainty, estimate.uncertainty),
            (self.loss, estimate.loss),
        ):
            if threshold is not None:
                if score is None:
                    raise ValueError("Unsupported diagnostic")
                comparisons.append(score >= threshold)
        return not comparisons or any(comparisons)


type DetectionKind = Literal[
    "observation", "score", "test", "prediction", "hypothesis"
]
type ParameterText = Annotated[StrictStr, Field(min_length=1, max_length=128)]
type Parameter = StrictBool | StrictInt | Number | ParameterText
type Rate = Annotated[Number, Field(ge=0, le=1)]
type Evidence = Annotated[
    dict[Name, Number], Field(min_length=1, max_length=16)
]


def _absent(value: object) -> bool:
    """Preserve historical digests and serialized event IDs for other models."""
    return value is None


class DiscoveryRequest(Contract):
    """Bound the search over an explicit whitelist of admitted dimensions."""

    series: Name
    parameters: Annotated[dict[Name, Parameter], Field(max_length=16)] = Field(
        default_factory=dict
    )
    alpha: Probability = 0.05
    max_axes: Annotated[StrictInt, Field(ge=1, le=12)] = 2
    max_depth: Annotated[StrictInt, Field(ge=1, le=12)] = 2


class Finding(Contract):
    """One evaluated comparison. Inactivity records an explicit negative result."""

    key: Key
    node: Key
    phenomenon: ParameterText
    kind: DetectionKind
    active: StrictBool
    value: Number
    threshold: Number
    evidence: Evidence
    p_value: Rate | None = None
    adjusted_p: Rate | None = None
    probability: Rate | None = None

    def metrics(self) -> Values:
        """Mirror detector outputs for numerical consumers without conflating kinds."""
        values: Values = {
            "value": self.value,
            "threshold": self.threshold,
            "active": float(self.active),
        }
        for name, metric in (
            ("p_value", self.p_value),
            ("adjusted_p", self.adjusted_p),
            ("probability", self.probability),
        ):
            if metric is not None:
                values[name] = metric
        return values

    @model_validator(mode="after")
    def semantics(self) -> Self:
        """Forbid exchanging a predictive probability and a test result."""
        if (self.kind == "prediction") != (self.probability is not None):
            raise ValueError("Invalid prediction semantics")
        if (self.kind == "test") != (self.p_value is not None) or (
            self.kind == "test"
        ) != (self.adjusted_p is not None):
            raise ValueError("Invalid significance semantics")
        return self


class DiscoveryReport(Contract):
    """The predeclared comparison family and its evaluated subset."""

    series: Name
    method: ParameterText
    evaluation: ParameterText
    assumptions: Label
    alpha: Probability
    family_size: Annotated[StrictInt, Field(ge=0, le=4096)]
    axes: Annotated[tuple[Axis, ...], Field(min_length=1, max_length=12)]
    findings: Annotated[tuple[Finding, ...], Field(max_length=512)]
    parameters: Annotated[dict[Name, Parameter], Field(max_length=16)] = Field(
        default_factory=dict
    )
    feature_roles: Annotated[dict[Name, Name], Field(max_length=32)] = Field(
        default_factory=dict
    )
    truncated: StrictBool

    def totals(self) -> Values:
        """Expose counts over evaluated findings rather than candidate paths."""
        return {
            "tested": float(len(self.findings)),
            "active": float(sum(f.active for f in self.findings)),
            "family_size": float(self.family_size),
        }

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Validate multiplicity and uniqueness before releasing the report."""
        if len(self.findings) > self.family_size or len(
            {f.key for f in self.findings}
        ) != len(self.findings):
            raise ValueError("Invalid finding identities")
        for finding in self.findings:
            if finding.p_value is not None:
                adjusted = min(1.0, finding.p_value * self.family_size)
                if finding.adjusted_p != adjusted or (
                    finding.active and adjusted > self.alpha
                ):
                    raise ValueError("Invalid Bonferroni adjustment")
        return self


class Plan(Contract):
    """Pipeline-owned execution policy. The data cannot select a handler."""

    axes: Annotated[tuple[Axis, ...], Field(min_length=1, max_length=12)]
    features: Annotated[tuple[Name, ...], Field(min_length=1, max_length=32)]
    version: Label
    discovery: DiscoveryRequest | None = Field(default=None, exclude_if=_absent)
    forecast: ForecastRequest | None = None
    crossed: StrictBool = False
    policy: Policy = Policy()
    workers: Annotated[StrictInt, Field(ge=1, le=8)] = 1
    batch: Annotated[StrictInt, Field(ge=1, le=64)] = 1
    budget: Annotated[StrictInt, Field(ge=1, le=512)] = 128
    overrides: Annotated[
        dict[Key, Literal["split", "keep", "merge"]], Field(max_length=128)
    ] = Field(default_factory=dict)

    @property
    def fields(self) -> set[str]:
        """Return the exact projection required from the admitted row type."""
        return (
            set(self.features)
            | ({self.forecast.tick} if self.forecast else set[str]())
            | {a.field for a in self.axes}
            | {a.longitude for a in self.axes if a.longitude}
        )

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Avoid ambiguous model input order."""
        if self.discovery and (
            self.crossed
            or self.forecast
            or len(set(self.axes)) != len(self.axes)
            or any(
                x is not None
                for x in (
                    self.policy.loss,
                    self.policy.uncertainty,
                    self.policy.heterogeneity,
                    self.policy.interval_width,
                )
            )
        ):
            raise ValueError(
                "Discovery requires distinct candidate axes and detector-owned thresholds"
            )
        if self.crossed and len(self.axes) < 2:
            raise ValueError("Crossing requires multiple axes")
        if len(set(self.features)) != len(self.features):
            raise ValueError("Duplicate model feature")
        return self


class Capabilities(Contract):
    """Model limits, independence, composition and concurrency promises."""

    kinds: frozenset[Kind] = frozenset(
        {"category", "relation", "time", "h3", "hierarchy", "grid"}
    )
    required: frozenset[Kind] = frozenset()
    context: Literal["independent", "parent", "shared", "previous"] = (
        "independent"
    )
    overlap: bool = False
    min_rows: Annotated[StrictInt, Field(ge=1)] = 1
    max_rows: Annotated[StrictInt, Field(ge=1)] = 16384
    max_batch: Annotated[StrictInt, Field(ge=1)] = 1
    parallelism: Annotated[StrictInt, Field(ge=1)] = 1
    reusable: bool = False
    aggregation: Literal["root", "custom"] = "root"
    reconcile: bool = False
    forecast: bool = False
    max_horizon: Annotated[StrictInt, Field(ge=1, le=512)] = 512
    max_nodes: Annotated[StrictInt, Field(ge=1, le=512)] = 512
    refinement: Label = "threshold"
    evaluation: Label = "unspecified"
    composition: Label | None = None
    uncertainty: Literal[
        "heuristic", "predictive_quantiles", "confidence_interval", "none"
    ] = "heuristic"

    def methods(self) -> Methods:
        """Describe model-owned calculation semantics for persisted reports."""
        return Methods(
            refinement=self.refinement,
            evaluation=self.evaluation,
            composition=self.composition or self.aggregation,
            uncertainty=self.uncertainty,
        )

    def check(self, plan: Plan, size: int) -> None:
        """Reject incompatible topology before any model code sees a row."""
        if self.forecast != (plan.forecast is not None) or (
            plan.forecast and plan.forecast.horizon > self.max_horizon
        ):
            raise ValueError("Incompatible forecast request")
        if plan.crossed and (not self.overlap or self.context == "previous"):
            raise ValueError(
                "Crossed hierarchies require overlapping membership support and no sequential dependencies"
            )
        kinds = {axis.kind for axis in plan.axes}
        if (
            not self.required <= kinds <= self.kinds
            or not self.min_rows <= size <= self.max_rows
        ):
            raise ValueError("Incompatible model constraints")
        for axis in plan.axes:
            if not self.overlap and (
                axis.kind == "relation"
                or (axis.stride and axis.stride != axis.width)
            ):
                raise ValueError("Model requires disjoint children")
        if self.context == "previous" and (
            plan.axes[-1].kind != "time"
            or any(axis.kind == "time" for axis in plan.axes[:-1])
            or self.reconcile
        ):
            raise ValueError(
                "Sequential execution requires one final time axis and no reconciliation"
            )


class Estimate(Contract):
    """Model-owned named outputs and optional refinement diagnostics."""

    values: Annotated[Values, Field(min_length=1, max_length=64)]
    heterogeneity: Metric | None = None
    uncertainty: Metric | None = None
    loss: Metric | None = None

    statistical: ConfidenceInterval | None = None

    @model_validator(mode="after")
    def target_present(self) -> Self:
        """Tie a confidence interval to a numeric estimate."""
        if self.statistical:
            self.number(self.statistical.target)
        return self

    def number(self, name: str) -> float:
        """Get a numeric output without coercing categorical predictions."""
        value = self.values.get(name)
        if not isinstance(value, float):
            raise ValueError("Expected a numeric output")
        return value


@dataclass(frozen=True, slots=True)
class Work:
    """A partition and only its declared context, with ordered feature names."""

    key: str
    features: tuple[str, ...]
    rows: tuple[Mapping[str, Cell], ...]
    context: Estimate | None
    depth: int
    label: str
    axis: Axis | None
    forecast: ForecastRequest | None = None


class Node(Contract):
    """One estimate in the tree. Split nodes are excluded from the final cut."""

    key: Key
    parent: Key | None
    depth: int
    label: str
    axis_index: Annotated[StrictInt, Field(ge=0, le=11)] | None = None
    size: int
    estimate: Estimate
    tables: Tables | None = Field(default=None, exclude_if=_absent)
    decision: Literal["split", "keep", "merge", "budget", "leaf"] = "leaf"


def _bind_metrics(node: Node, finding: Finding | None) -> None:
    """Check every mirrored scalar before a consumer can project the node."""
    metrics = finding.metrics() if finding else {}
    for name in (
        "active",
        "value",
        "threshold",
        "p_value",
        "adjusted_p",
        "probability",
    ):
        if name in metrics:
            if node.estimate.number(name) != metrics[name]:
                raise ValueError("Invalid discovery metric")
        elif name in node.estimate.values:
            raise ValueError("Unbound discovery metric")


class Report(Contract):
    """Replayable predictions, without timings, opaque handles or source rows."""

    model: str
    version: str
    methods: Methods | None = None
    tables: Tables | None = Field(default=None, exclude_if=_absent)
    discovery: DiscoveryReport | None = Field(default=None, exclude_if=_absent)
    replay_digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = None
    plan_digest: str
    node_bytes: Annotated[StrictInt, Field(ge=1, le=512 * 1024)]
    data_digest: str
    nodes: Annotated[tuple[Node, ...], Field(min_length=1, max_length=512)]
    aggregate: Annotated[Values, Field(min_length=1, max_length=64)]

    @model_validator(mode="after")
    def bind_findings(self) -> Self:
        """Require one parent-first tree with metrics matching its discovery evidence."""
        discovery = self.discovery
        if self.tables is not None:
            if (
                not discovery
                or not discovery.findings
                or not self.nodes
                or discovery.findings[0].node != self.nodes[0].key
            ):
                raise ValueError("Tables require an evaluated discovery root")
        elif any(node.tables is not None for node in self.nodes):
            raise ValueError("Local tables require a root result")
        if discovery is None:
            return self
        totals = discovery.totals()
        if self.aggregate != totals or any(
            type(v) is not float for v in self.aggregate.values()
        ):
            raise ValueError("Invalid discovery aggregate")
        findings = {item.node: item for item in discovery.findings}
        if len(findings) != len(discovery.findings):
            raise ValueError("Duplicate comparison")
        seen: dict[str, Node] = {}
        for node in self.nodes:
            if (
                node.key in seen
                or node.size < 1
                or node.estimate.number("support") != node.size
            ):
                raise ValueError("Invalid discovery support")
            if node.parent is None:
                if seen or node.depth != 0 or node.axis_index is not None:
                    raise ValueError("Invalid discovery root")
            else:
                parent = seen.get(node.parent)
                if (
                    parent is None
                    or parent.decision != "split"
                    or node.depth != parent.depth + 1
                    or node.axis_index is None
                    or node.axis_index >= len(discovery.axes)
                    or node.size >= parent.size
                    or node.estimate.number("reference")
                    != parent.size - node.size
                ):
                    raise ValueError("Invalid comparison parent")
            seen[node.key] = node
            finding = findings.pop(node.key, None)
            if node.tables is not None and (not node.parent or finding is None):
                raise ValueError("Local tables require an evaluated child")
            _bind_metrics(node, finding)
        if findings:
            raise ValueError("Unbound discovery finding")
        return self
