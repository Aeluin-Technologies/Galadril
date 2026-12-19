"""Operator-owned model admission for native Vision execution."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from galadril_pipeline.config import PipelineStep

_ERU = frozenset(
    {"eru", "galadril_inference.models.text.eru.EruExtractorModel"}
)
_INTERNAL = frozenset(
    {
        "galadril_inference.models.statistics.RobustLocation",
        "galadril_inference.models.statistics.MedianInterval",
        "galadril_inference.models.statistics.PooledMean",
        "galadril_inference.models.statistics.WindowSmoother",
        "galadril_inference.models.discovery.RobustOutlier",
        "galadril_inference.models.discovery.SlopeBreak",
        "galadril_inference.models.discovery.DistributionShift",
        "galadril_inference.models.discovery.GroupDisparity",
        "galadril_inference.models.discovery.ThresholdForecast",
        "galadril_inference.models.process.ObjectCentricProcess",
    }
)
_TRANSFER = "gol_transfer_symbol_key"


def broker_configured() -> bool:
    """Partial configuration must never silently restore direct loading."""
    return any(
        name in os.environ
        for name in (
            "GALADRIL_MODEL_GATEWAY_URL",
            "GALADRIL_MODEL_WORKLOAD_KEY_FILE",
            "GALADRIL_MODEL_RAY_BIND",
            "GALADRIL_MODEL_RAY_KEY_FILE",
        )
    )


def is_eru(model: str | None) -> bool:
    """The Eru catalog class and its registered name share one fixed bridge."""
    return model in _ERU


def native_allowed(model: str) -> bool:
    """Limit native artifact loading to installed numerical kernels."""
    return model in _INTERNAL


def check_model_step(
    step: PipelineStep, bindings: frozenset[str] = frozenset()
) -> None:
    """Bind logical, pinned and deterministic publications before actor creation."""
    from galadril_pipeline.config import StepType

    from galadril_vision.adapters.entity_embedding import EntityEmbeddingStep

    if step.type is not StepType.INFERENCE:
        return

    if step.model in bindings and not broker_configured():
        return

    options: Mapping[str, object] = step.params.model_extra or {}
    target: object = options.get(_TRANSFER)
    if (
        step.artifact_path is not None
        or not step.ontology_required
        or not isinstance(target, str)
        or not target.strip()
    ):
        raise ValueError("A logical model and GOL transfer are required")

    if step.model_requirement is not None:
        # PipelineStep has already validated the closed logical parameter set.
        return

    if step.model == EntityEmbeddingStep.MODEL:
        capability = EntityEmbeddingStep.CAPABILITY
        allowed = {_TRANSFER, "embedding_space_id"}
    elif step.model in _ERU:
        capability = "core.model.eru"
        allowed = {
            _TRANSFER,
            "action",
            "gol_state_symbol_key",
            "gol_derived_symbol_key",
        }
    elif step.model in _INTERNAL and "partition" in options:
        capability = None
        allowed = {
            _TRANSFER,
            "gol_symbol_key",
            "partition",
            "scenario",
            "investigate",
            "ontology_id",
        }
    else:
        raise ValueError("Inference requires a logical model slot")

    if step.capability_id not in {None, capability} or options.keys() - allowed:
        raise ValueError("Invalid native calculation binding")
