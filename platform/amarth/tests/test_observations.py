"""Tests for heterogeneous ESKG observation-window preparation."""

from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock, patch

import numpy as np
import pytest
from amarth import (
    CausalLink,
    GraphRelationshipObservation,
    Observation,
    ObservationWindow,
    prepare_observation_window,
)
from pydantic import ValidationError


def test_link_without_structural_evidence_defaults_to_ineligible() -> None:
    """Missing eligibility must never turn into a counterfactual claim."""
    link = CausalLink(
        source_feature="x",
        target_feature="y",
        confidence_score=1.0,
        time_lag_seconds=1.0,
        lag_steps=1,
        effect_size=0.8,
        stability=1.0,
        method="tigramite.pcmci",
    )
    assert link.supports_counterfactual is False


def test_prepare_observation_window_joins_multimodal_features() -> None:
    """Preserves scalar, vector, ontology, and derived relationship evidence."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    window = ObservationWindow(
        start=start,
        end=start + timedelta(seconds=8),
        bucket=timedelta(seconds=1),
        observations=(
            Observation(
                observation_id="vision-1",
                graph_node_id="face-event",
                observed_at=start,
                observation_type="FacialExpressionShift",
                scalar_values={"confidence": 0.94},
                embeddings={"facial_embedding": (0.1, 0.2, 0.3)},
            ),
            Observation(
                observation_id="text-1",
                graph_node_id="text-state",
                observed_at=start + timedelta(seconds=3),
                observation_type="TextSentimentChange",
                scalar_values={"sentiment": -0.8},
                embeddings={"text_embedding": (0.4, 0.5)},
            ),
        ),
        relationships=(
            GraphRelationshipObservation(
                source_node_id="face-event",
                target_node_id="text-state",
                relationship_type="TRIGGERS",
                observed_at=start + timedelta(seconds=3),
            ),
        ),
    )

    prepared = prepare_observation_window(window)

    assert len(prepared.frame) == 9
    assert prepared.sampling_interval_seconds == 1.0
    assert {
        "FacialExpressionShift.confidence",
        "FacialExpressionShift.facial_embedding",
        "TextSentimentChange.sentiment",
        "TextSentimentChange.text_embedding",
        "relationship.TRIGGERS",
    }.issubset(prepared.frame.columns)
    np.testing.assert_array_equal(
        prepared.frame.loc[0, "FacialExpressionShift.facial_embedding"],
        np.asarray((0.1, 0.2, 0.3)),
        strict=True,
    )
    np.testing.assert_equal(
        prepared.frame.loc[1, "FacialExpressionShift.confidence"], np.nan
    )
    assert (
        prepared.frame.loc[1, "FacialExpressionShift.facial_embedding"] is None
    )
    np.testing.assert_equal(
        prepared.frame.loc[0, "TextSentimentChange.sentiment"], np.nan
    )
    assert prepared.frame.loc[0, "TextSentimentChange.text_embedding"] is None
    assert prepared.frame.loc[1, "relationship.TRIGGERS"] == 0.0
    assert prepared.feature_node_ids["FacialExpressionShift"] == ("face-event",)
    assert prepared.feature_node_ids["TextSentimentChange"] == ("text-state",)


@pytest.mark.parametrize("width_us", [1, 100, 100_000, 333_333, 1_000_000])
def test_closed_ticks_preserve_scalar_vector_and_relationship_boundaries(
    width_us: int,
) -> None:
    """A sample one microsecond before a boundary must stay in the previous cell."""
    origin = datetime(2026, 8, 24, tzinfo=UTC)
    step = timedelta(microseconds=width_us)
    boundary = origin + 3 * step
    before = boundary - timedelta(microseconds=1)
    times = (before, boundary, origin + 29 * step)
    window = ObservationWindow(
        start=origin,
        end=times[-1],
        bucket=step,
        observations=tuple(
            Observation(
                observation_id=str(i),
                graph_node_id="sensor",
                observed_at=at,
                observation_type="Probe",
                scalar_values={"value": float(i)},
                embeddings={"vector": (float(i),)},
            )
            for i, at in enumerate(times)
        ),
        relationships=tuple(
            GraphRelationshipObservation(
                source_node_id="sensor",
                target_node_id="event",
                relationship_type="OCCUR",
                observed_at=at,
            )
            for at in times
        ),
    )
    frame = prepare_observation_window(window).frame
    assert len(frame) == 30
    for i, tick in enumerate((2, 3, 29)):
        assert frame.loc[tick, "timestamp"] == origin + tick * step
        assert frame.loc[tick, "Probe.value"] == i
        np.testing.assert_array_equal(
            frame.loc[tick, "Probe.vector"], np.array([float(i)]), strict=True
        )
        assert frame.loc[tick, "relationship.OCCUR"] == 1
    np.testing.assert_equal(frame.loc[4, "Probe.value"], np.nan)


def test_dense_storage_is_created_once_per_feature() -> None:
    """Repeated evidence must not allocate another full column at every tick."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    width = timedelta(seconds=1)
    window = ObservationWindow(
        start=start,
        end=start + 29 * width,
        bucket=width,
        observations=tuple(
            Observation(
                observation_id=str(i),
                graph_node_id="node",
                observed_at=start + i * width,
                observation_type="Probe",
                scalar_values={"value": float(i)},
            )
            for i in range(30)
        ),
        relationships=tuple(
            GraphRelationshipObservation(
                source_node_id="node",
                target_node_id="event",
                relationship_type="OCCUR",
                observed_at=start + i * width,
            )
            for i in range(30)
        ),
    )
    full = Mock(wraps=np.full)
    zeros = Mock(wraps=np.zeros)
    with patch(
        "amarth.observations.np",
        wraps=np,
        full=full,
        zeros=zeros,
        float64=np.float64,
        nan=np.nan,
    ):
        frame = prepare_observation_window(window).frame
    assert frame["relationship.OCCUR"].sum() == 30
    assert frame["Probe.value"].sum() == sum(range(30))
    counts = (full.call_count, zeros.call_count)
    assert counts == (1, 1)


@pytest.mark.parametrize("as_link", [False, True])
def test_window_rejects_ambiguous_evidence_times(as_link: bool) -> None:
    """Reject missing offsets explicitly before any machine-local conversion."""
    origin = datetime(2026, 8, 24, tzinfo=UTC)
    at = origin.replace(tzinfo=None)
    with pytest.raises(ValidationError, match="timezone-aware"):
        ObservationWindow(
            start=origin,
            end=origin + timedelta(seconds=30),
            bucket=timedelta(seconds=1),
            observations=()
            if as_link
            else (
                Observation(
                    observation_id="naive",
                    graph_node_id="sensor",
                    observed_at=at,
                    observation_type="Probe",
                ),
            ),
            relationships=(
                GraphRelationshipObservation(
                    source_node_id="sensor",
                    target_node_id="event",
                    relationship_type="OCCUR",
                    observed_at=at,
                ),
            )
            if as_link
            else (),
        )


def test_window_refuses_unrepresentable_and_foreign_instants() -> None:
    """Keep clock errors explicit even for calls outside window construction."""
    origin = datetime(2026, 8, 24, tzinfo=UTC)
    window = ObservationWindow(
        start=origin,
        end=origin + timedelta(seconds=1),
        bucket=timedelta(milliseconds=300),
        observations=(),
    )
    assert window.bucket_index(window.end) == 3
    with pytest.raises(ValueError, match="outside"):
        window.bucket_index(window.end + timedelta(microseconds=1))
    with pytest.raises(ValueError, match="UTC range"):
        window.bucket_index(
            datetime.min.replace(tzinfo=timezone(timedelta(hours=1)))
        )


def test_observation_window_rejects_out_of_window_observation() -> None:
    """Rejects evidence that would silently contaminate a causal time slice."""
    start = datetime(2026, 8, 24, tzinfo=UTC)

    try:
        ObservationWindow(
            start=start,
            end=start + timedelta(seconds=3),
            bucket=timedelta(seconds=1),
            observations=(
                Observation(
                    observation_id="late",
                    graph_node_id="node-late",
                    observed_at=start + timedelta(seconds=4),
                    observation_type="LateObservation",
                ),
            ),
        )
    except ValueError as exc:
        assert "outside the observation window" in str(exc)
    else:
        raise AssertionError("Expected out-of-window evidence to be rejected")


@pytest.mark.parametrize(
    ("scalar_values", "embeddings", "message"),
    [
        (
            {"score": float("nan")},
            {},
            "scalar observation values must be finite",
        ),
        ({}, {"vector": ()}, "must not be empty"),
        ({}, {"vector": (1.0, float("inf"))}, "must contain finite values"),
    ],
)
def test_observation_rejects_invalid_numerical_payloads(
    scalar_values: dict[str, float],
    embeddings: dict[str, tuple[float, ...]],
    message: str,
) -> None:
    """Rejects values that would corrupt downstream numerical inference."""
    with pytest.raises(ValidationError, match=message):
        Observation(
            observation_id="invalid",
            graph_node_id="node",
            observed_at=datetime(2026, 8, 24, tzinfo=UTC),
            observation_type="Signal",
            scalar_values=scalar_values,
            embeddings=embeddings,
        )


@pytest.mark.parametrize(
    ("start", "end", "bucket", "message"),
    [
        (
            datetime(2026, 8, 24),
            datetime(2026, 8, 25),
            timedelta(seconds=1),
            "timezone-aware",
        ),
        (
            datetime(2026, 8, 24, tzinfo=UTC),
            datetime(2026, 8, 24, tzinfo=UTC),
            timedelta(seconds=1),
            "end must follow start",
        ),
        (
            datetime(2026, 8, 24, tzinfo=UTC),
            datetime(2026, 8, 25, tzinfo=UTC),
            timedelta(0),
            "bucket must be positive",
        ),
    ],
)
def test_observation_window_rejects_invalid_bounds(
    start: datetime, end: datetime, bucket: timedelta, message: str
) -> None:
    """Rejects invalid time bounds and sampling cadence."""
    with pytest.raises(ValidationError, match=message):
        ObservationWindow(
            start=start,
            end=end,
            bucket=bucket,
            observations=(),
        )


def test_observation_window_rejects_out_of_window_relationship() -> None:
    """Rejects relationship evidence outside the causal observation window."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    relationship = GraphRelationshipObservation(
        source_node_id="source",
        target_node_id="target",
        relationship_type="TRIGGERS",
        observed_at=start + timedelta(seconds=2),
    )
    with pytest.raises(
        ValidationError, match="relationship 'TRIGGERS'.*outside"
    ):
        ObservationWindow(
            start=start,
            end=start + timedelta(seconds=1),
            bucket=timedelta(seconds=1),
            observations=(),
            relationships=(relationship,),
        )


def test_prepare_observation_window_rejects_embedding_shape_drift() -> None:
    """Rejects one feature family changing vector dimensions over time."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    observations = (
        Observation(
            observation_id="one",
            graph_node_id="node-one",
            observed_at=start,
            observation_type="Signal",
            embeddings={"vector": (1.0, 2.0)},
        ),
        Observation(
            observation_id="two",
            graph_node_id="node-two",
            observed_at=start + timedelta(seconds=1),
            observation_type="Signal",
            embeddings={"vector": (1.0,)},
        ),
    )
    window = ObservationWindow(
        start=start,
        end=start + timedelta(seconds=1),
        bucket=timedelta(seconds=1),
        observations=observations,
    )

    with pytest.raises(ValueError, match="changed dimensions"):
        prepare_observation_window(window)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
