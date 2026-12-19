"""Project one explicitly selected, Gateway-admitted estimate into Amarth."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from amarth.observations import Observation
from galadril_inference.partition.contracts import Estimate, Forecast, Structure
from galadril_ontology import GolDenied
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

type _Id = Annotated[StrictStr, Field(min_length=1, max_length=128)]
type _NodeKey = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{32}$")]


class PartitionInput(BaseModel):
    """Pin one result and its exact path in an immutable pipeline declaration."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True
    )
    pipeline: _Id
    revision: _Id
    step: _Id
    run_id: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
    node: _NodeKey
    alias: Annotated[StrictStr, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")]
    tick_unit: Literal["s", "ms", "ns"]

    @property
    def target(self) -> str:
        """Return the standalone target for this result."""
        return f"partition:{self.alias}"


class _Node(BaseModel):
    key: _NodeKey
    estimate: Estimate


class _Result(BaseModel):
    pipeline: _Id
    revision: _Id
    step: _Id
    run_id: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
    event_id: Annotated[StrictStr, Field(min_length=1, max_length=512)]
    observed_ms: StrictInt
    nodes: Annotated[tuple[_Node, ...], Field(min_length=1, max_length=512)]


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


def project_result(
    source: PartitionInput, payload: object, start: datetime, end: datetime
) -> tuple[Observation, ...]:
    """Reject stale coordinates and restrict forecast horizons to elapsed time.

    Gateway rechecks receipt, field access and IFC before the payload arrives.
    No categorical label is coerced into an ordinal feature. Each node describes
    one series to prevent averaging parent and overlapping child predictions.
    """
    try:
        report = _Result.model_validate(payload)
        if (report.pipeline, report.revision, report.step, report.run_id) != (
            source.pipeline,
            source.revision,
            source.step,
            source.run_id,
        ):
            raise ValueError("Stale partition reference")
        (node,) = tuple(
            node for node in report.nodes if node.key == source.node
        )
        return _project(
            node.estimate,
            source,
            report.event_id,
            _instant(report.observed_ms, "ms"),
            start,
            end,
        )
    except (ValueError, OverflowError):
        raise GolDenied("Partition evidence unavailable") from None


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
