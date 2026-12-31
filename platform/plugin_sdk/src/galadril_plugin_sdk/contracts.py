"""Versioned deployment contracts and typed extension points for plugin authors."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from operator import not_
from typing import Annotated, Literal, Protocol
from urllib.parse import urlsplit

from galadril_pipeline.capabilities import (
    Capability,
    CapabilityCatalog,
    CapabilityKind,
    CapabilityTarget,
    PluginId,
)
from galadril_pipeline.config import (
    IngestionName,
    ModelRequirement,
    PipelineStep,
)
from galadril_pipeline.events import PipelineCommand
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from galadril_plugin_sdk.frontend import FrontendDescriptor
from galadril_plugin_sdk.ontologies import (
    GolPackageManifest,
    OntologyDependency,
    OntologyId,
    PluginVersionPin,
)
from galadril_plugin_sdk.science import scientific_provider


@dataclass(frozen=True, slots=True)
class PluginScope:
    """Pins plugin resources to the same trusted identity as built-in handlers."""

    tenant_id: str
    pipeline_id: str
    revision_id: str
    execution_id: str | None = None


class StepHandler(Protocol):
    """Avoids coupling the plugin SDK to Vision infrastructure imports."""

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]: ...


type HandlerFactory = Callable[[PluginScope, PipelineStep], StepHandler]
type ServiceFactory = Callable[[Mapping[str, str]], object]


class Binding(BaseModel):
    """Only deployment manifests can name executable factories."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    pipeline: str | None = None
    proposal: str | None = None
    proposal_schema: dict[str, JsonValue] | None = None
    scribe: str | None = None
    mcp_provider: str | None = None
    mcp: Literal["registry"] | None = None
    model: str | None = None
    skill: str | None = None
    skill_references: tuple[str, ...] = Field(default=(), max_length=8)
    service: str | None = None

    @model_validator(mode="after")
    def validate_skill_references(self) -> Binding:
        """Keep supplementary instructions inside the deployed plugin package."""
        if self.skill_references and self.skill is None:
            raise ValueError("Skill references require a primary resource")
        for path in self.skill_references:
            if (
                len(path) > 192
                or not path.endswith(".md")
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or not all(
                    char.isascii() and (char.isalnum() or char in "_/.-")
                    for char in path
                )
            ):
                raise ValueError("Invalid packaged skill reference")
        return self

    @model_validator(mode="after")
    def separate_registered_mcp(self) -> Binding:
        """A Registry-dispatched tool never creates a local factory."""
        if self.mcp is not None and any(
            value is not None
            for value in (
                self.pipeline,
                self.proposal,
                self.proposal_schema,
                self.scribe,
                self.mcp_provider,
                self.model,
                self.skill,
                self.service,
            )
        ):
            raise ValueError("Registry MCP requires a metadata-only binding")
        return self

    @model_validator(mode="after")
    def validate_proposal(self) -> Binding:
        """Keep proposal bindings separate from privileged service factories."""
        schema = self.proposal_schema
        if self.proposal is None and schema is None:
            return self
        if (
            self.proposal is None
            or schema is None
            or not _closed_object_schema(schema)
            or self.pipeline is not None
            or self.scribe is not None
            or self.model is not None
            or self.skill is not None
            or self.service is not None
        ):
            raise ValueError("Invalid isolated proposal binding")
        return self


def _closed_object_schema(schema: Mapping[str, JsonValue]) -> bool:
    return (
        schema.get("type") == "object"
        and schema.get("additionalProperties") is False
    )


class NativeService(BaseModel):
    """Native executables are declared only by trusted packaged manifests."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    runtime: Literal["native"]
    command: tuple[str, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def executable(self) -> NativeService:
        if not self.command[0].startswith("/") or any(
            not value
            or len(value) > 256
            or any(char in value for char in "\r\n\x00")
            for value in self.command
        ):
            raise ValueError(
                "Native service requires an absolute packaged executable"
            )
        return self


class RegistryMcpRequirements(BaseModel):
    """Requests an audience and scopes without assigning their authority."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    resource: str = Field(min_length=1, max_length=2048)
    scopes: tuple[str, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def valid_requirements(self) -> RegistryMcpRequirements:
        try:
            parts = urlsplit(self.resource)
            port = parts.port
        except ValueError:
            raise ValueError("Invalid Registry MCP requirements") from None
        if (
            not self.resource.startswith("https://")
            or parts.hostname is None
            or parts.username is not None
            or port == 0
            or any(
                not ch.isascii()
                or not ch.isprintable()
                or ch.isspace()
                or ch in "?#\\"
                for ch in self.resource
            )
            or len(set(self.scopes)) != len(self.scopes)
            or any(
                not 1 <= len(scope) <= 128
                or any(not 33 <= ord(ch) <= 126 for ch in scope)
                for scope in self.scopes
            )
        ):
            raise ValueError("Invalid Registry MCP requirements")
        return self


class IngestionRequirement(BaseModel):
    """Declare one desired source without granting access to its data."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    slot: IngestionName
    pipeline_id: IngestionName
    source_id: IngestionName


type SourceReference = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]


class SourceContribution(BaseModel):
    """Reference a reviewed acquisition bundle without configuring its runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    id: SourceReference
    title: str = Field(
        pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9 _.-]{0,94}[A-Za-z0-9])?$"
    )
    component: SourceReference
    kamelet: SourceReference | None = None
    adapter: SourceReference
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class PluginManifest(BaseModel):
    """Rejects a partially executable inventory before constructing any clients."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1
    id: PluginId
    version: PluginVersionPin
    requires: dict[PluginId, PluginVersionPin] = Field(
        default_factory=dict, max_length=32
    )
    ontology_dependencies: dict[OntologyId, OntologyDependency] = Field(
        default_factory=dict, max_length=32
    )
    ingestion_requirements: tuple[IngestionRequirement, ...] = Field(
        default=(), max_length=32, exclude_if=not_
    )
    acquisition_sources: tuple[SourceContribution, ...] = Field(
        default=(), max_length=32, exclude_if=not_
    )
    model_requirements: tuple[ModelRequirement, ...] = Field(
        default=(), max_length=32, exclude_if=not_
    )
    capabilities: tuple[Capability, ...] = Field(max_length=128)
    bindings: dict[str, Binding] = Field(max_length=128)
    document_templates: tuple[str, ...] = Field(default=(), max_length=32)
    ontologies: tuple[GolPackageManifest, ...] = Field(
        default=(), max_length=32
    )
    services: dict[str, str | NativeService] = Field(
        default_factory=dict, max_length=16
    )
    frontend: dict[str, FrontendDescriptor] = Field(
        default_factory=dict, max_length=32
    )

    def scientific_step(
        self,
        capability_id: str,
        *,
        step: str,
        input_from: tuple[str, ...],
    ) -> PipelineStep:
        """Pin an isolated algorithm to its release and logical GOL target.

        The caller supplies graph inputs. Registry resolves the actual plan,
        publication and tenant-specific authority before execution.
        """
        for item in self.capabilities:
            if item.id != capability_id:
                continue
            provider = scientific_provider(item)
            if provider is None:
                break
            provider.validate_package(self.ontologies, self.requires)
            result = PipelineStep.model_validate(
                {
                    "step": step,
                    "type": "algorithm",
                    "input_from": input_from,
                    "capability_id": item.id,
                    "capability_version": self.version,
                    "ontology_required": True,
                    "params": {"gol_transfer_symbol_key": provider.symbol_key},
                }
            )
            provider.validate_step(result)
            return result
        raise ValueError("Undeclared scientific capability")

    def model_step(
        self,
        slot: str,
        *,
        step: str,
        input_from: tuple[str, ...],
        transfer_symbol: str,
    ) -> PipelineStep:
        """Project one manifest requirement into a host-owned inference step.

        The manifest owns the capability. The caller binds the graph inputs
        and transfer target. Registry resolves the actual implementation at
        execution time under the workload's authenticated tenant.
        """
        requirement = next(
            (item for item in self.model_requirements if item.slot == slot),
            None,
        )
        if requirement is None:
            raise ValueError("Undeclared plugin model slot")
        return PipelineStep.model_validate(
            {
                "step": step,
                "type": "inference",
                "input_from": input_from,
                "model_requirement": requirement,
                "ontology_required": True,
                "params": {"gol_transfer_symbol_key": transfer_symbol},
            }
        )

    @model_validator(mode="after")
    def coherent(self) -> PluginManifest:
        if len({item.id for item in self.acquisition_sources}) != len(
            self.acquisition_sources
        ):
            raise ValueError("Repeated acquisition source")
        if len({item.slot for item in self.ingestion_requirements}) != len(
            self.ingestion_requirements
        ):
            raise ValueError("Repeated logical ingestion slot")
        if len({item.slot for item in self.model_requirements}) != len(
            self.model_requirements
        ):
            raise ValueError("Repeated logical model slot")
        for resource in self.document_templates:
            if (
                not resource.endswith(".json")
                or len(resource) > 192
                or any(part in {"", ".", ".."} for part in resource.split("/"))
                or not all(
                    char.isascii() and (char.isalnum() or char in "_/.-")
                    for char in resource
                )
            ):
                raise ValueError("Invalid packaged template resource")
        catalog = CapabilityCatalog(capabilities=self.capabilities)
        if self.id in {"core", "user"} or self.id in self.requires:
            raise ValueError("Reserved or recursive plugin identity")
        if set(self.bindings) != {item.id for item in catalog.capabilities}:
            raise ValueError(
                "Every plugin capability requires an exact binding"
            )
        if self.frontend.keys() - self.bindings.keys():
            raise ValueError(
                "Frontend contributions require an owned capability"
            )
        packaged = {package.id: package for package in self.ontologies}
        if len(packaged) != len(self.ontologies):
            raise ValueError("Repeated packaged ontology")
        contexts = {
            context.ontology_id
            for descriptor in self.frontend.values()
            if (context := descriptor.business_context) is not None
        }
        if contexts - packaged.keys() != self.ontology_dependencies.keys():
            raise ValueError(
                "Business context requires one packaged ontology or an exact external pin"
            )
        if any(
            pin.plugin_id not in self.requires
            for pin in self.ontology_dependencies.values()
        ):
            raise ValueError(
                "External ontology requires an explicit plugin dependency"
            )
        if any(
            self.requires.get(plugin) != version
            for name in contexts.intersection(packaged)
            for plugin, version in packaged[name].requires_plugins.items()
        ):
            raise ValueError(
                "Business context cannot rely on an optional ontology"
            )
        prefix = f"galadril_plugins.{self.id}."
        for path in (
            *(path for path in self.services.values() if isinstance(path, str)),
            *(
                path
                for binding in self.bindings.values()
                for path in (
                    binding.pipeline,
                    binding.proposal,
                    binding.scribe,
                    binding.mcp_provider,
                    binding.model,
                )
                if path
            ),
        ):
            if not path.startswith(prefix) or any(
                not part.isidentifier() for part in path.split(".")
            ):
                raise ValueError(
                    "Executable binding must belong to the packaged plugin"
                )
        for item in self.capabilities:
            if item.step_type in {"route", "pipeline", "forward"}:
                raise ValueError(
                    "Branch routing and transfers are native pipeline control"
                )
            if (
                item.origin != "plugin"
                or item.plugin_id != self.id
                or item.plugin_version != self.version
                or item.execution != "registered"
            ):
                raise ValueError(
                    "Plugin capability ownership or version mismatch"
                )
            binding = self.bindings[item.id]
            provider = scientific_provider(item)
            if provider is not None:
                if not binding.proposal or binding.mcp_provider is not None:
                    raise ValueError("Expected an isolated scientific proposal")
                provider.validate_package(self.ontologies, self.requires)
            if self.model_requirements and (
                binding.model is not None
                or item.kind is CapabilityKind.MODEL
                or item.compatibility.allowed_models
            ):
                raise ValueError(
                    "Logical model requirements exclude direct model bindings"
                )
            if binding.mcp_provider is not None and (
                item.kind is not CapabilityKind.MCP
                or item.targets != (CapabilityTarget.SCRIBE,)
            ):
                raise ValueError("Provider requires an MCP capability")
            mcp = item.parameters_schema.get("x-galadril-mcp")
            if isinstance(mcp, dict) and "binding" in mcp:
                raise ValueError("Only the host can annotate the MCP binding")
            if binding.mcp is not None:
                if item.kind is not CapabilityKind.MCP or item.targets != (
                    CapabilityTarget.SCRIBE,
                ):
                    raise ValueError(
                        "Registry MCP requires a Scribe MCP capability"
                    )
                RegistryMcpRequirements.model_validate(mcp)
                continue
            if binding.proposal is not None:
                if (
                    item.kind is not CapabilityKind.ALGORITHM
                    or item.step_type != "algorithm"
                    or item.targets != (CapabilityTarget.PIPELINE,)
                    or not _closed_object_schema(item.parameters_schema)
                ):
                    raise ValueError("Invalid pipeline proposal capability")
                continue
            if CapabilityTarget.PIPELINE in item.targets:
                if item.kind is CapabilityKind.INPUT:
                    if (
                        binding.service not in self.services
                        or item.step_type != "source"
                    ):
                        raise ValueError(
                            "Input capability requires a declared service"
                        )
                elif binding.pipeline is None or item.step_type is None:
                    raise ValueError(
                        "Pipeline capability requires an execution factory"
                    )
            if CapabilityTarget.SCRIBE in item.targets:
                if item.kind is CapabilityKind.SKILL:
                    if (
                        binding.skill is None
                        or binding.skill.startswith("/")
                        or ".." in binding.skill.split("/")
                    ):
                        raise ValueError(
                            "Skill requires a packaged relative resource"
                        )
                elif item.kind is CapabilityKind.MODEL:
                    if binding.model is None:
                        raise ValueError(
                            "Scribe models require a model factory"
                        )
                elif binding.scribe is None:
                    raise ValueError(
                        "Scribe capability requires a toolset factory"
                    )
        return self


@dataclass(frozen=True, slots=True)
class PackagedSkill:
    """Full deferred material and optional primary text for coordinated writing."""

    capability: Capability
    instructions: str
    primary: str | None = None
