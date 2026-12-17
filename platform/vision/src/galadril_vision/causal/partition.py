"""Project one explicitly selected, Gateway-admitted estimate into Amarth."""

from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Annotated, Literal, Self

from amarth.observations import Observation
from galadril_inference.partition.contracts import (
    Estimate,
    Forecast,
    Structure,
    Tables,
)
from galadril_ontology import GolDenied
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

type _Id = Annotated[StrictStr, Field(min_length=1, max_length=128)]
type _RunKey = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
type _NodeKey = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{32}$")]


type _Name = Annotated[
    StrictStr, Field(pattern=r"^[a-zA-Z_][a-zA-Z_0-9]{0,127}$")
]


class Measurement(BaseModel):
    """Select numeric columns from a single-row table at the selected observation."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True
    )
    table: _Name
    columns: Annotated[tuple[_Name, ...], Field(min_length=1, max_length=32)]

    def project(self, tables: Tables | None) -> Estimate:
        """Reject missing samples, repeated events, coercions and lossy casts."""
        rows = tables.get(self.table) if tables else None
        if not rows or len(rows) != 1:
            raise ValueError("Expected one observation")
        (record,) = rows
        metrics: dict[str, float] = {}
        for key in self.columns:
            raw: object = record.get(key)
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError("Expected numeric evidence")
            scalar = float(raw)
            if not isfinite(scalar) or raw != scalar:
                raise ValueError("Inexact measurement")
            metrics[key] = scalar
        return Estimate.model_validate({"values": metrics})


def _absent(value: object) -> bool:
    return value is None


class PartitionInput(BaseModel):
    """Pin one result and its exact path in an immutable pipeline declaration."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True
    )
    pipeline: _Id
    revision: _Id
    step: _Id
    run_id: _RunKey
    node: _NodeKey
    alias: Annotated[StrictStr, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")]
    tick_unit: Literal["s", "ms", "ns"]

    measurement: Measurement | None = Field(default=None, exclude_if=_absent)
    previous_runs: Annotated[tuple[_RunKey, ...], Field(max_length=31)] = ()

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Require one distinct signed run per intended time point."""
        if (
            len(set((*self.previous_runs, self.run_id)))
            != len(self.previous_runs) + 1
        ):
            raise ValueError("Repeated discovery run")
        if self.measurement:
            columns = self.measurement.columns
            if len(set(columns)) != len(columns):
                raise ValueError("Duplicate measurement")
        return self

    @property
    def target(self) -> str:
        """Return the standalone target for this result."""
        return f"partition:{self.alias}"


class _Node(BaseModel):
    key: _NodeKey
    tables: Tables | None = None
    estimate: Estimate


class _Finding(BaseModel):
    key: _NodeKey
    node: _NodeKey


class _Discovery(BaseModel):
    series: _Id
    findings: Annotated[tuple[_Finding, ...], Field(max_length=512)]


class _Result(BaseModel):
    pipeline: _Id
    revision: _Id
    step: _Id
    run_id: _RunKey
    event_id: Annotated[StrictStr, Field(min_length=1, max_length=512)]
    observed_ms: StrictInt
    nodes: Annotated[tuple[_Node, ...], Field(min_length=1, max_length=512)]
    discovery: _Discovery | None = None
    tables: Tables | None = None
    parent_run: _RunKey | None = None

    def track(self, node: str) -> tuple[str, str]:
        if not self.discovery or self.parent_run:
            raise ValueError("Expected an original discovery")
        (key,) = tuple(f.key for f in self.discovery.findings if f.node == node)
        return self.discovery.series, key


class _History(_Result):
    previous: Annotated[tuple[_Result, ...], Field(max_length=31)] = ()


def _instant(tick: int, unit: str) -> datetime:
    nanos = tick * {"s": 1_000_000_000, "ms": 1_000_000, "ns": 1}[unit]
    micros, remainder = divmod(nanos, 1000)
    if remainder:
        raise ValueError("Amarth requires microsecond-aligned ticks")
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=micros)


def _project(
    estimate: Estimate,
    source: PartitionInput,
    event: str,
    observed: datetime,
    start: datetime,
    end: datetime,
) -> tuple[Observation, ...]:
    scalars: dict[datetime, dict[str, float]] = {}
    vectors: dict[str, tuple[float, ...]] = {}
    if observed > end:
        raise ValueError("Future result")
    for name, value in estimate.values.items():
        if isinstance(value, Forecast):
            for i, tick in enumerate(value.ticks):
                instant = _instant(tick, source.tick_unit)
                if start <= instant <= end and instant >= observed:
                    row = scalars.setdefault(instant, {})
                    row[name] = value.point[i]
                    for quantile in value.quantiles:
                        row[f"{name}.q{quantile.probability}"] = (
                            quantile.values[i]
                        )
            continue
        if observed < start:
            continue
        entries = (
            value.fields.items()
            if isinstance(value, Structure)
            else (("", value),)
        )
        for field, item in entries:
            key = f"{name}.{field}" if field else name
            if isinstance(item, float):
                scalars.setdefault(observed, {})[key] = item
            elif isinstance(item, tuple):
                scalars.setdefault(observed, {})
                vectors[key] = item
    return tuple(
        Observation(
            observation_id=f"partition:{source.run_id}:{source.node}:{at.isoformat()}",
            graph_node_id=event,
            observed_at=at,
            observation_type=source.alias,
            scalar_values=row,
            embeddings=vectors if at == observed else {},
        )
        for at, row in sorted(scalars.items())
    )


def _observations(
    source: PartitionInput, report: _History, start: datetime, end: datetime
) -> tuple[Observation, ...]:
    runs = (*report.previous, report)
    if tuple(item.run_id for item in runs) != (
        *source.previous_runs,
        source.run_id,
    ):
        raise ValueError("Stale partition reference")
    track = report.track(source.node) if report.previous else None
    observations: list[Observation] = []
    previous_ms: int | None = None
    for item in runs:
        if (item.pipeline, item.revision, item.step) != (
            source.pipeline,
            source.revision,
            source.step,
        ):
            raise ValueError("Different producer")
        (node,) = tuple(n for n in item.nodes if n.key == source.node)
        if track is not None and (
            item.track(source.node) != track
            or (previous_ms is not None and item.observed_ms <= previous_ms)
            or any(
                not isinstance(metric, float)
                for metric in node.estimate.values.values()
            )
        ):
            raise ValueError("Incompatible discovery history")
        estimate = node.estimate
        if source.measurement is not None:
            item.track(source.node)
            tables = item.tables if node is item.nodes[0] else node.tables
            estimate = source.measurement.project(tables)
        elif item.discovery is not None:
            # Exclude deterministic transforms of the same statistic from
            # causal search. A node without a finding is not an observation.
            item.track(source.node)
            estimate = Estimate(
                values={
                    name: value
                    for name, value in estimate.values.items()
                    if name in {"value", "support"}
                    or (name == "reference" and value != 0.0)
                }
            )
            if "value" not in estimate.values:
                raise ValueError("Missing discovery statistic")
        previous_ms = item.observed_ms
        observations.extend(
            _project(
                estimate,
                source.model_copy(update={"run_id": item.run_id}),
                item.event_id,
                _instant(item.observed_ms, "ms"),
                start,
                end,
            )
        )
    return tuple(observations)


def _check_discovery_grid(
    rows: tuple[Observation, ...],
    start: datetime,
    end: datetime,
    bucket: timedelta,
) -> None:
    """Keep the temporal search floor independent of Amarth's imputation."""
    if (
        bucket <= timedelta(0)
        or len(rows) < 30
        or len(rows) != (end - start) // bucket + 1
    ):
        raise GolDenied("Incomplete discovery grid")
    columns = rows[0].scalar_values.keys()
    for index, row in enumerate(rows):
        position = (row.observed_at - start) // bucket
        if position != index or row.scalar_values.keys() != columns:
            raise GolDenied("Irregular discovery grid")


def project_result(
    source: PartitionInput,
    payload: object,
    start: datetime,
    end: datetime,
    *,
    analysis_bucket: timedelta | None = None,
    require_measurements: bool = False,
) -> tuple[Observation, ...]:
    """Reject stale coordinates and restrict forecast horizons to elapsed time.

    Gateway rechecks receipt, field access and IFC before the payload arrives.
    No categorical label is coerced into an ordinal feature. Each node describes
    one series to prevent averaging parent and overlapping child predictions.
    The runner supplies its analysis bucket to require measured discovery
    samples throughout the entire inclusive grid before any cache access.
    """
    try:
        report = _History.model_validate(payload)
        if require_measurements and report.discovery is None:
            raise GolDenied("Interventions require measured observations")
        rows = _observations(source, report, start, end)
    except (ValueError, OverflowError):
        raise GolDenied("Partition evidence unavailable") from None
    if report.discovery is not None and analysis_bucket is not None:
        _check_discovery_grid(rows, start, end, analysis_bucket)
    return rows


def check_grid(observations: tuple[Observation, ...], buckets: int) -> None:
    """Bound the dense scalar and PCA inputs created from sparse predictions."""
    names = {name for row in observations for name in row.scalar_values}
    dimensions = {
        name: len(vector)
        for row in observations
        for name, vector in row.embeddings.items()
    }
    width = len(names) + sum(dimensions.values())
    if buckets > 1_000_000 or buckets * width > 4_000_000:
        raise GolDenied("Partition dense grid exceeds the analysis budget")
