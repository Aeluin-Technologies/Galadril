"""Typed ESKG observation-window contracts and zero-copy-aware preparation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from importlib import import_module
from importlib.metadata import version
from math import isfinite
from statistics import median_low
from typing import Literal, Protocol, runtime_checkable

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator


def _instant(value: datetime) -> datetime:
    """Compare elapsed instants without altering signed timestamps or assuming local time."""
    if value.utcoffset() is None:
        raise ValueError("observation window timestamps must be timezone-aware")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("observation time is outside the UTC range") from exc


class GraphRelationshipObservation(BaseModel):
    """Represents ontology or analytically derived graph evidence."""

    model_config = ConfigDict(frozen=True)

    source_node_id: str
    target_node_id: str
    relationship_type: str
    observed_at: datetime
    properties: dict[str, str | float | int | bool | None] = Field(
        default_factory=dict
    )


class Observation(BaseModel):
    """Represents one heterogeneous observation backed by an ESKG node."""

    model_config = ConfigDict(frozen=True)

    observation_id: str
    graph_node_id: str
    observed_at: datetime
    observation_type: str
    scalar_values: dict[str, float] = Field(default_factory=dict)
    embeddings: dict[str, tuple[float, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_embedding_dimensions(self) -> Observation:
        """Rejects empty vectors because their feature shape is undefined."""
        if any(not isfinite(value) for value in self.scalar_values.values()):
            raise ValueError("scalar observation values must be finite")
        for name, vector in self.embeddings.items():
            if not vector:
                raise ValueError(f"embedding '{name}' must not be empty")
            if any(not isfinite(value) for value in vector):
                raise ValueError(
                    f"embedding '{name}' must contain finite values"
                )
        return self


class ObservationWindow(BaseModel):
    """Defines an immutable, bounded ESKG evidence window."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    start: datetime
    end: datetime
    bucket: timedelta
    observations: tuple[Observation, ...]
    relationships: tuple[GraphRelationshipObservation, ...] = ()

    @model_validator(mode="after")
    def validate_bounds(self) -> ObservationWindow:
        """Prevents temporal leakage and invalid sampling intervals."""
        start, end = _instant(self.start), _instant(self.end)
        if end <= start:
            raise ValueError("observation window end must follow start")
        if self.bucket <= timedelta(0):
            raise ValueError("observation window bucket must be positive")
        for observation in self.observations:
            if not start <= _instant(observation.observed_at) <= end:
                raise ValueError(
                    f"observation '{observation.observation_id}' is outside "
                    "the observation window"
                )
        for relationship in self.relationships:
            if not start <= _instant(relationship.observed_at) <= end:
                raise ValueError(
                    f"relationship '{relationship.relationship_type}' is "
                    "outside the observation window"
                )
        return self

    def bucket_index(self, at: datetime) -> int:
        """Return the zero-based elapsed tick for one admitted instant.

        Aware times may have different offsets or share a zone with a clock
        transition. Exact duration division keeps every left boundary and
        the inclusive endpoint in the correct bucket.

        Raises:
            ValueError: The instant lacks an offset or lies outside the window.
        """
        start, current = _instant(self.start), _instant(at)
        if not start <= current <= _instant(self.end):
            raise ValueError("instant outside the observation window")
        return (current - start) // self.bucket

    def matches_bounds(self, start: datetime, end: datetime) -> bool:
        """Compare a replay's aware bounds by instant, including a repeated local hour.

        Raises:
            ValueError: A timestamp has no offset or cannot be expressed in UTC.
        """
        return _instant(self.start) == _instant(start) and _instant(
            self.end
        ) == _instant(end)


class PreparedObservationWindow(BaseModel):
    """Contains the aligned numerical input and ESKG provenance index."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    frame: pd.DataFrame
    vector_columns: tuple[str, ...]
    feature_node_ids: dict[str, tuple[str, ...]]
    sampling_interval_seconds: float


class _PcmciEvidence(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )


class PcmciCell(_PcmciEvidence):
    """One signed ParCorr statistic with raw MCI p and local BH q."""

    source: int = Field(ge=0)
    target: int = Field(ge=0)
    lag: int = Field(gt=0)
    statistic: float = Field(ge=-1, le=1)
    p_value: float = Field(ge=0, le=1)
    q_value: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_adjustment(self) -> PcmciCell:
        """Refuse an adjusted value below its raw test probability."""
        if self.q_value < self.p_value:
            raise ValueError("invalid PCMCI adjustment")
        return self


@runtime_checkable
class _AdjustmentReference(Protocol):
    def false_discovery_control(
        self, ps: list[float], *, axis: None, method: Literal["bh"]
    ) -> np.ndarray[tuple[int], np.dtype[np.float64]]: ...


def _verify_lagged_bh(cells: tuple[PcmciCell, ...]) -> None:
    """Check the full positive-lag family independently of Tigramite."""
    reference = import_module("scipy.stats")
    if version("scipy") != "1.18.1" or not isinstance(
        reference, _AdjustmentReference
    ):
        raise ValueError("unsupported BH reference")
    # Canonical ordering includes self-history and excludes lag-zero padding.
    # SciPy multiplies by m/rank where Tigramite divides by rank/m.
    expected = reference.false_discovery_control(
        [cell.p_value for cell in cells], axis=None, method="bh"
    )
    if expected.shape != (len(cells),) or not np.allclose(
        [cell.q_value for cell in cells],
        expected,
        rtol=8 * np.finfo(np.float64).eps,
        atol=0,
    ):
        raise ValueError("inconsistent full-family PCMCI BH adjustment")


def require_pcmci_history(samples: int, width: int, tau_max: int) -> None:
    """Require room for centered current and lagged columns after cutoff.

    Tigramite aligns MCI tests at 2*tau_max to include lagged parents of
    the source. This profile requires the entire aligned design to have
    full column rank, a sufficient guard independent of parent selection.
    """
    cutoff = 2 * tau_max
    if samples - cutoff <= width * (cutoff + 1):
        raise ValueError("insufficient PCMCI history for full rank")


class PcmciWindow(_PcmciEvidence):
    """Private, complete tests for a single measured regular window.

    Profile v1 fixes Tigramite 5.2.10.1 PCMCI, analytic ParCorr, PC alpha
    0.2, MCI alpha 0.05, maximum conditioning dimension 5 and lagged BH.
    SciPy 1.18.1 independently verifies the full BH adjustment on replay.
    Raw values still require source-bound replay before scientific use.
    """

    profile: Literal["pcmci.parcorr.bh.v1"]
    columns: tuple[str, ...] = Field(min_length=2, max_length=32)
    first_sample: datetime
    last_sample: datetime
    cadence: timedelta = Field(gt=timedelta(0))
    samples: int = Field(ge=30, le=10_000)
    tau_max: int = Field(ge=1, le=12)
    cells: tuple[PcmciCell, ...] = Field(max_length=32 * 32 * 12)

    @model_validator(mode="after")
    def validate_family(self) -> PcmciWindow:
        """Reject missing, duplicated, reordered or misaddressed tests."""
        width = len(self.columns)
        if len(set(self.columns)) != width or any(
            not name or name.strip() != name for name in self.columns
        ):
            raise ValueError("invalid PCMCI column manifest")
        if (
            self.first_sample.utcoffset() != timedelta(0)
            or self.last_sample.utcoffset() != timedelta(0)
            or self.samples <= 3 * self.tau_max
            or divmod(self.last_sample - self.first_sample, self.cadence)
            != (self.samples - 1, timedelta(0))
        ):
            raise ValueError("invalid PCMCI sampling grid")
        require_pcmci_history(self.samples, width, self.tau_max)
        if len(self.cells) != width * width * self.tau_max:
            raise ValueError("incomplete PCMCI family")
        for index, cell in enumerate(self.cells):
            pair, offset = divmod(index, self.tau_max)
            if (cell.source, cell.target) != divmod(
                pair, width
            ) or cell.lag != offset + 1:
                raise ValueError("inconsistent PCMCI cell order")
        _verify_lagged_bh(self.cells)
        return self


class WindowEvidence(BaseModel):
    """One analyzed interval, bounded by its first and last observed rows.

    The statistic is the signed partial correlation at the selected lag.
    Unsupported means the discovery graph omitted this edge. It conveys
    neither a test result nor evidence of absence.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    first_sample: datetime
    last_sample: datetime
    samples: int = Field(gt=0)
    supported: bool
    lag_steps: int | None = Field(default=None, ge=0)
    statistic: float | None = Field(default=None, strict=True, ge=-1.0, le=1.0)
    p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    q_value: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_support(self) -> WindowEvidence:
        """Reject impossible time bounds or statistics without support."""
        if (
            self.first_sample.utcoffset() is None
            or self.last_sample.utcoffset() is None
            or _instant(self.first_sample) > _instant(self.last_sample)
        ):
            raise ValueError("invalid discovery window bounds")
        if not self.supported and any(
            value is not None
            for value in (
                self.lag_steps,
                self.statistic,
                self.p_value,
                self.q_value,
            )
        ):
            raise ValueError("unsupported windows cannot have edge statistics")
        if (
            self.statistic is not None
            or self.p_value is not None
            or self.q_value is not None
        ):
            if (
                self.p_value is None
                or self.q_value is None
                or self.q_value < self.p_value
            ):
                raise ValueError(
                    "expected paired raw and BH-adjusted probabilities"
                )
            if self.lag_steps is None or not 0 < self.lag_steps < self.samples:
                raise ValueError("PCMCI tests require an observed positive lag")
        return self


def representative_window(windows: tuple[WindowEvidence, ...]) -> int:
    """Choose the earliest witness at the lower median observed lag.

    The legacy projection has room for only one pair of lag and statistic.
    Keep the pair from one actual observation even across sign changes.
    Older supporting windows may omit their lag altogether.
    """
    supported = [i for i, window in enumerate(windows) if window.supported]
    if not supported:
        raise ValueError("missing supporting window")
    lags = [w.lag_steps for w in windows if w.lag_steps is not None]
    if not lags:
        return supported[0]
    lag = median_low(lags)
    return next(i for i in supported if windows[i].lag_steps == lag)


class CausalLink(BaseModel):
    """Directional evidence with a legacy numerical score.

    For temporal discovery, confidence_score is the fraction of analyzed
    windows supporting the link. It has no causal probability interpretation.
    A single window may expose its local tests on the link for compatibility.
    """

    model_config = ConfigDict(frozen=True)

    source_feature: str
    target_feature: str
    confidence_score: float = Field(ge=0.0, le=1.0)
    time_lag_seconds: float = Field(ge=0.0)
    lag_steps: int = Field(ge=0)
    effect_size: float
    p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    q_value: float | None = Field(default=None, ge=0.0, le=1.0)
    stability: float = Field(ge=0.0, le=1.0)
    method: str
    source_node_ids: tuple[str, ...] = ()
    target_node_ids: tuple[str, ...] = ()
    supports_counterfactual: bool = False
    window_evidence: tuple[WindowEvidence, ...] = ()
    score_kind: Literal["window_support_fraction", "provided"] = "provided"

    @model_validator(mode="after")
    def validate_summary(self) -> CausalLink:
        """Prevent local significance from becoming a multi-window claim."""
        windows = self.window_evidence
        if not windows:
            if self.score_kind != "provided":
                raise ValueError("support fraction requires analyzed windows")
            return self
        count = sum(w.supported for w in windows)
        if (
            not count
            or self.score_kind != "window_support_fraction"
            or self.confidence_score != self.stability
            or self.stability != count / len(windows)
        ):
            raise ValueError("inconsistent window support")
        if any(
            _instant(a.last_sample) >= _instant(b.first_sample)
            for a, b in zip(windows, windows[1:], strict=False)
        ):
            raise ValueError("discovery windows overlap or are out of order")
        witness = windows[representative_window(windows)]
        if self.lag_steps != (witness.lag_steps or 0):
            raise ValueError("summary lag disagrees with supporting windows")
        # Older reports carry no statistic. Once a report supplies this
        # evidence, require a complete, consistent set of supporting values.
        statistics = [w.statistic for w in windows if w.statistic is not None]
        if statistics and (
            len(statistics) != count or self.effect_size != witness.statistic
        ):
            raise ValueError(
                "summary statistic disagrees with supporting windows"
            )
        local = windows[0] if len(windows) == 1 else None
        if (self.p_value, self.q_value) != (
            (local.p_value, local.q_value) if local else (None, None)
        ):
            raise ValueError("significance must remain window-local")
        return self


type _FloatColumn = np.ndarray[tuple[int], np.dtype[np.float64]]


def _relationship_counts(
    window: ObservationWindow, bucket_count: int
) -> dict[str, _FloatColumn]:
    """Accumulate multiplicities into one zero-initialized array per relationship type."""
    columns: dict[str, _FloatColumn] = {}
    for relationship in window.relationships:
        column = f"relationship.{relationship.relationship_type.upper()}"
        if column not in columns:
            columns[column] = np.zeros(bucket_count, dtype=np.float64)
        row = window.bucket_index(relationship.observed_at)
        columns[column][row] += 1.0
    return columns


def prepare_observation_window(
    window: ObservationWindow,
) -> PreparedObservationWindow:
    """Aligns heterogeneous ESKG evidence without unpacking dense vectors."""
    origin = _instant(window.start)
    bucket_count = window.bucket_index(window.end) + 1
    timestamps = [
        (origin + window.bucket * index).astimezone(window.start.tzinfo)
        for index in range(bucket_count)
    ]

    scalar_accumulators: dict[tuple[str, int], list[float]] = {}
    vector_accumulators: dict[tuple[str, int], list[np.ndarray]] = {}
    feature_nodes: dict[str, set[str]] = {}

    for observation in window.observations:
        row = window.bucket_index(observation.observed_at)
        feature_nodes.setdefault(observation.observation_type, set()).add(
            observation.graph_node_id
        )
        for name, value in observation.scalar_values.items():
            column = f"{observation.observation_type}.{name}"
            scalar_accumulators.setdefault((column, row), []).append(value)
        for name, vector in observation.embeddings.items():
            column = f"{observation.observation_type}.{name}"
            vector_accumulators.setdefault((column, row), []).append(
                np.asarray(vector, dtype=np.float64)
            )

    columns: dict[str, _FloatColumn] = {
        column: np.full(bucket_count, np.nan, dtype=np.float64)
        for column in dict.fromkeys(name for name, _ in scalar_accumulators)
    }
    for (column, row), values in scalar_accumulators.items():
        columns[column][row] = float(np.mean(values))

    vector_columns = tuple(sorted({key[0] for key in vector_accumulators}))
    vector_data: dict[str, np.ndarray] = {}
    for column in vector_columns:
        column_vectors = [
            vector
            for (feature, _), vectors in vector_accumulators.items()
            if feature == column
            for vector in vectors
        ]
        dimensions = {vector.shape for vector in column_vectors}
        if len(dimensions) != 1:
            raise ValueError(f"embedding '{column}' changed dimensions")
        data = np.empty(bucket_count, dtype=object)
        data.fill(None)
        vector_data[column] = data
    for (column, row), vectors in vector_accumulators.items():
        dimensions = {vector.shape for vector in vectors}
        if len(dimensions) != 1:
            raise ValueError(
                f"embedding '{column}' changed dimensions within one bucket"
            )
        vector_data[column][row] = np.mean(vectors, axis=0)

    frame = pd.DataFrame(
        {
            "timestamp": timestamps,
            **columns,
            **vector_data,
            **_relationship_counts(window, bucket_count),
        }
    )
    return PreparedObservationWindow(
        frame=frame,
        vector_columns=vector_columns,
        feature_node_ids={
            feature: tuple(sorted(node_ids))
            for feature, node_ids in feature_nodes.items()
        },
        sampling_interval_seconds=window.bucket.total_seconds(),
    )
