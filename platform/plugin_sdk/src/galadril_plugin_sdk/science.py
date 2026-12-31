"""Scientific roles on registered capabilities, with GOL-owned semantics."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from galadril_pipeline.capabilities import (
    Capability,
    CapabilityCatalog,
    CapabilityKind,
    CapabilityTarget,
)
from galadril_pipeline.config import PipelineStep
from pydantic import BaseModel, ConfigDict, JsonValue, model_validator

from galadril_plugin_sdk.ontologies import (
    GolPackageManifest,
    LocalSymbol,
    OntologyId,
)

_ANNOTATION = "x-galadril-science"

type ProposalHandler = Callable[
    [JsonValue, dict[str, JsonValue]], Awaitable[dict[str, JsonValue]]
]
"""An asynchronous proposal factory receiving only the approved projection."""


class ScientificOperation(StrEnum):
    """Discoverable provider roles, independent of the worker language."""

    IDENTIFY = "identify"
    READ = "read"
    VALIDATE = "validate"
    COMPILE = "compile"
    EXPORT = "export"
    MODEL = "model"
    SOLVE = "solve"
    ESTIMATE = "estimate"
    CALIBRATE = "calibrate"
    CAUSAL = "causal"
    FORECAST = "forecast"
    SIMULATE = "simulate"
    SCENARIO = "scenario"
    OPTIMIZE = "optimize"
    EXPERIMENT = "experiment"
    DIAGNOSE = "diagnose"
    CONTRIBUTE = "contribute"
    CERTIFY = "certify"
    VERIFY = "verify"


class ScientificContract(BaseModel):
    """Name one logical transfer target without claiming access or certification."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    operation: ScientificOperation
    ontology_id: OntologyId
    target: LocalSymbol

    @property
    def symbol_key(self) -> str:
        """Return the qualified selection used by the transfer contract."""
        return f"{self.ontology_id}::{self.target}"

    @model_validator(mode="after")
    def bounded(self) -> ScientificContract:
        """Respect the maximum size of a Registry contract target."""
        if len(self.symbol_key) > 256:
            raise ValueError("Oversized scientific target")
        return self


@dataclass(frozen=True, slots=True)
class ScientificProvider:
    """A catalog entry, never permission to execute a proposal."""

    capability: Capability
    contract: ScientificContract

    @property
    def operation(self) -> ScientificOperation:
        """Return the role advertised by the selected release."""
        return self.contract.operation

    @property
    def symbol_key(self) -> str:
        """Return the qualified transfer target for pipeline authoring."""
        return self.contract.symbol_key

    def validate_package(
        self,
        packages: tuple[GolPackageManifest, ...],
        requires: dict[str, str],
    ) -> None:
        """Reject ambiguous, unavailable or mismatched GOL contracts."""
        identifier = self.capability.id
        owners = [p for p in packages if identifier in p.contracts]
        if len(owners) != 1:
            raise ValueError("Expected one scientific ontology contract")
        (package,) = owners
        contract = package.contracts[identifier]
        if (
            package.id != self.contract.ontology_id
            or contract.mode != "required"
            or contract.targets != (self.symbol_key,)
            or not package.requires_plugins.items() <= requires.items()
        ):
            raise ValueError("Scientific transfer contract mismatch")

    def validate_step(self, step: PipelineStep) -> None:
        """Reject changes to the isolated projection or release pin."""
        if (
            step.capability_id != self.capability.id
            or step.capability_version != self.capability.plugin_version
            or step.type.value != "algorithm"
            or not step.ontology_required
            or step.params.trigger.value != "manual"
            or step.params.cron is not None
            or step.params.retry_policy.max_retries != 0
            or step.params.model_extra
            != {"gol_transfer_symbol_key": self.symbol_key}
        ):
            raise ValueError("Scientific step does not match its contract")


def scientific_provider(capability: Capability) -> ScientificProvider | None:
    """Read an optional annotation, rejecting malformed or unbound entries."""
    schema = capability.parameters_schema
    if _ANNOTATION not in schema:
        return None
    if (
        capability.origin != "plugin"
        or capability.execution != "registered"
        or capability.kind is not CapabilityKind.ALGORITHM
        or capability.step_type != "algorithm"
        or capability.targets != (CapabilityTarget.PIPELINE,)
        or schema.get("additionalProperties") is not False
        or schema.keys() != {"type", "additionalProperties", _ANNOTATION}
    ):
        raise ValueError("Expected an isolated scientific algorithm")
    contract = ScientificContract.model_validate(schema[_ANNOTATION])
    return ScientificProvider(capability, contract)


def scientific_providers(
    catalog: CapabilityCatalog,
) -> tuple[ScientificProvider, ...]:
    """Project an already scoped catalog without importing any provider."""
    return tuple(
        provider
        for item in catalog.capabilities
        if (provider := scientific_provider(item)) is not None
    )
