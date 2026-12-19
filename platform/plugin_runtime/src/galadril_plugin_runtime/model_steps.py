"""Host admission for logical model steps and legacy algorithm compatibility."""

import re
from collections.abc import Iterable

from galadril_pipeline.capabilities import (
    Capability,
    CapabilityKind,
    builtin_catalog,
)
from galadril_pipeline.config import PipelineConfig, PipelineStep, StepType
from galadril_plugin_sdk.contracts import PluginManifest
from pydantic import JsonValue, TypeAdapter

_PARAMS = TypeAdapter(dict[str, JsonValue])
_RESERVED = frozenset(
    {
        "apikey",
        "artifactpath",
        "authorization",
        "baseurl",
        "credential",
        "credentials",
        "endpoint",
        "model",
        "modelalias",
        "modelclass",
        "modelid",
        "modelname",
        "modelrequirement",
        "modelrequirements",
        "modelslot",
        "provider",
        "secret",
    }
)


def _check_parameters(value: JsonValue) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower().replace("_", "").replace("-", "") in _RESERVED:
                raise ValueError(
                    "Plugin parameters cannot override model routing"
                )
            _check_parameters(child)
    elif isinstance(value, list):
        for child in value:
            _check_parameters(child)


def validate_plugin_step(
    step: PipelineStep, capability: Capability, installed: Iterable[Capability]
) -> None:
    """Only legacy algorithms may constrain an inert compatibility label."""
    if step.artifact_path is not None or step.model_requirement is not None:
        raise ValueError("Plugin implementations cannot bind model artifacts")
    _check_parameters(
        _PARAMS.validate_python(step.params.model_extra or {}, strict=True)
    )
    label = step.model
    if label is None:
        return
    if (
        capability.kind is not CapabilityKind.ALGORITHM
        or capability.step_type != "algorithm"
        or label not in capability.compatibility.allowed_models
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", label)
        or any(
            item.kind is CapabilityKind.MODEL
            and label
            in {
                item.id,
                item.id.rsplit(".", 1)[-1],
                item.model_class,
                item.name,
            }
            for item in (*builtin_catalog().capabilities, *installed)
        )
    ):
        raise ValueError("Plugin step cannot select a model")


def handler_step(step: PipelineStep) -> PipelineStep:
    """Remove compatibility metadata before loading or invoking any factory."""
    return step.model_copy(deep=True, update={"model": None})


def validate_model_pipeline(
    pipeline: PipelineConfig, owners: Iterable[PluginManifest]
) -> None:
    """Recheck a plugin-authored projection before publishing a pipeline."""
    requirements = {
        (requirement.slot, requirement.capability)
        for manifest in owners
        for requirement in manifest.model_requirements
    }
    for source in pipeline.sources:
        _check_parameters(
            _PARAMS.validate_python(source.model_extra or {}, strict=True)
        )
    for step in pipeline.pipeline:
        if (
            step.model_requirement is not None
            and (step.model_requirement.slot, step.model_requirement.capability)
            not in requirements
        ):
            raise ValueError("Undeclared plugin model requirement")
        if (
            step.artifact_path is not None
            or step.model is not None
            or (
                step.type is StepType.INFERENCE
                and step.model_requirement is None
            )
        ):
            raise ValueError("Plugin pipelines require logical models")
        _check_parameters(
            _PARAMS.validate_python(step.params.model_extra or {}, strict=True)
        )
