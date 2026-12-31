"""Validated deployment inventory; tenant data cannot select executable imports."""

from __future__ import annotations

import importlib
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from inspect import iscoroutinefunction
from os import environ
from pathlib import Path
from types import MappingProxyType
from typing import cast

from galadril_pipeline.capabilities import (
    Capability,
    CapabilityCatalog,
    CapabilityKind,
    CapabilityTarget,
    builtin_catalog,
)
from galadril_pipeline.config import PipelineConfig, PipelineStep, Source
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_sdk.contracts import (
    HandlerFactory,
    NativeService,
    PackagedSkill,
    PluginManifest,
    PluginScope,
    RegistryMcpRequirements,
    ServiceFactory,
    StepHandler,
)
from galadril_plugin_sdk.science import scientific_provider
from galadril_plugin_sdk.validation import (
    ParameterValidator,
    compile_parameters,
    validate_parameters,
)
from opentelemetry import trace
from opentelemetry.trace import StatusCode
from pydantic import (
    JsonValue,
    TypeAdapter,
)
from structlog.stdlib import get_logger

from galadril_plugin_runtime.model_steps import (
    handler_step,
    validate_model_pipeline,
    validate_plugin_step,
)

logger = get_logger(__name__)

_MAX_DEPLOYED_PLUGINS = 32
_DISTRIBUTION = Path("/site-packages")
_MAX_MANIFEST_BYTES = 256 * 1024
_PROPOSAL_AUTHORIZATION_PARAMETERS = frozenset(
    {"gol_transfer_symbol_key", "gol_required_symbols", "gol_allowed_kinds"}
)
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class PluginExecutionError(RuntimeError):
    """Keeps provider exceptions and private plugin inputs out of transport logs."""


class PluginServiceUnavailableError(ValueError):
    """The selected service cannot be started from the active inventory."""


@dataclass(frozen=True, slots=True)
class UnavailablePlugin:
    """Reports deployment faults without retaining exception messages or inputs."""

    stage: str
    error_type: str


@dataclass(frozen=True, slots=True)
class ProposalContract:
    """An installed proposal's executable reference and input/output shapes."""

    path: str
    _parameters: ParameterValidator
    _output: ParameterValidator
    _admit: Callable[[], None]

    def load_factory(self) -> Callable[..., object]:
        """Import the package-owned entrypoint inside the isolated process."""
        self._admit()
        factory = _load(self.path)
        if not iscoroutinefunction(factory):
            raise ValueError("Proposal must be asynchronous")
        delegate = cast(Callable[..., Awaitable[object]], factory)

        async def invoke(*args: object, **kwargs: object) -> object:
            self._admit()
            return await delegate(*args, **kwargs)

        return invoke

    def validate_parameters(self, parameters: Mapping[str, JsonValue]) -> None:
        """Check only business arguments admitted by the caller."""
        self._admit()
        validate_parameters(self._parameters, parameters)

    def validate_output(self, value: object) -> dict[str, JsonValue]:
        """Check the package's declared object shape without releasing effects."""
        result = _JSON_OBJECT.validate_python(value, strict=True)
        validate_parameters(self._output, result)
        return result


@dataclass(frozen=True, slots=True)
class _ScopedHandler:
    scope: PluginScope
    step: PipelineStep
    delegate: StepHandler
    admit: Callable[[], None]

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        self.admit()
        if command.tenant_id != self.scope.tenant_id:
            raise ValueError("Plugin command tenant does not match its binding")
        if (
            (
                self.scope.execution_id is not None
                and command.pipeline != self.scope.execution_id
            )
            or step != self.step
            or command.step != self.step.step
            or command.step_type != self.step.type
        ):
            raise ValueError(
                "Plugin command does not match its published binding"
            )
        with trace.get_tracer("galadril.plugins").start_as_current_span(
            "plugin.step.execute",
            attributes={
                "capability.id": self.step.capability_id or "",
                "tenant.id": self.scope.tenant_id,
            },
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                return await self.delegate.execute(
                    command, handler_step(self.step)
                )
            except Exception as error:
                span.set_status(StatusCode.ERROR)
                logger.warning(
                    "plugin.step.failed",
                    capability_id=self.step.capability_id,
                    error_type=type(error).__name__,
                )
                raise PluginExecutionError(
                    "Plugin step execution failed"
                ) from None


def _load(path: str) -> Callable[..., object]:
    module, name = path.rsplit(".", 1)
    value: object = getattr(importlib.import_module(module), name, None)
    if not callable(value):
        raise ValueError("Plugin binding must be callable")
    return value


def _deployment_selection(selection: str) -> set[str] | None:
    if selection == "*":
        return None
    if len(selection) > _MAX_DEPLOYED_PLUGINS * 65:
        raise ValueError("Plugin deployment allowlist exceeds limit")
    names = selection.split(",") if selection else []
    enabled = set(names)
    if len(enabled) != len(names) or len(enabled) > _MAX_DEPLOYED_PLUGINS:
        raise ValueError("Invalid plugin deployment allowlist")
    return enabled


def _read_manifest(resource: Traversable, plugin: str) -> PluginManifest:
    """Checks the byte budget and package ownership before validating schemas."""
    with resource.open("rb") as stream:
        data = stream.read(_MAX_MANIFEST_BYTES + 1)
    if len(data) > _MAX_MANIFEST_BYTES:
        raise ValueError("Plugin manifest exceeds limit")
    manifest = PluginManifest.model_validate_json(data)
    if manifest.id != plugin:
        raise ValueError("Plugin package and manifest identity disagree")
    for capability in manifest.capabilities:
        compile_parameters(capability.parameters_schema)
    return manifest


def _dependencies_available(
    manifest: PluginManifest, installed: Mapping[str, PluginManifest]
) -> bool:
    """Check plugin releases and the exact exporter of each external package."""
    for dependency, version in manifest.requires.items():
        owner = installed.get(dependency)
        if owner is None or owner.version != version:
            return False
    for name, pin in manifest.ontology_dependencies.items():
        owner = installed.get(pin.plugin_id)
        if owner is None or not any(
            package.id == name
            and package.version == pin.version
            and all(
                owner.requires.get(plugin) == version
                or manifest.requires.get(plugin) == version
                for plugin, version in package.requires_plugins.items()
            )
            for package in owner.ontologies
        ):
            return False
    return True


def _resolve_deployment(
    manifests: Mapping[str, PluginManifest],
    unavailable: dict[str, UnavailablePlugin],
) -> tuple[PluginManifest, ...]:
    """Admits version-matched dependencies before their dependents."""
    claims = Counter(
        package.id for item in manifests.values() for package in item.ontologies
    )
    installed = dict(manifests)
    for identifier, manifest in manifests.items():
        if any(claims[package.id] != 1 for package in manifest.ontologies):
            unavailable[identifier] = UnavailablePlugin(
                "dependency", "AmbiguousOntology"
            )
            del installed[identifier]
    pending = dict(installed)
    ready: dict[str, PluginManifest] = {}
    while pending:
        pending_count = len(pending)
        for identifier, manifest in tuple(pending.items()):
            if not _dependencies_available(manifest, installed):
                unavailable[identifier] = UnavailablePlugin(
                    "dependency", "DependencyUnavailable"
                )
                del installed[identifier]
            elif manifest.requires.keys() <= ready.keys():
                ready[identifier] = manifest
            else:
                continue
            del pending[identifier]
        if len(pending) == pending_count:
            for identifier in pending:
                unavailable[identifier] = UnavailablePlugin(
                    "dependency", "DependencyCycle"
                )
            break
    return tuple(ready.values())


class PluginRegistry:
    """Snapshots one reviewed deployment bundle for constant-time execution lookup."""

    __slots__ = (
        "catalog",
        "_manifests",
        "_bindings",
        "_factories",
        "_parameters",
        "_proposals",
        "_capabilities",
        "_unavailable",
    )

    def __init__(self, manifests: Sequence[PluginManifest]) -> None:
        self._unavailable: dict[str, UnavailablePlugin] = {}
        manifests = tuple(
            PluginManifest.model_validate(item.model_copy(deep=True))
            for item in manifests
        )
        self._manifests = {item.id: item for item in manifests}
        if (
            len(self._manifests) != len(manifests)
            or len(manifests) > _MAX_DEPLOYED_PLUGINS
        ):
            raise ValueError("Plugin identities must be bounded and unique")
        faults: dict[str, UnavailablePlugin] = {}
        _resolve_deployment(self._manifests, faults)
        if faults:
            if any(
                fault.error_type == "DependencyCycle"
                for fault in faults.values()
            ):
                raise ValueError("Plugin dependency cycle")
            raise ValueError(
                "Plugin dependency version is unavailable or ambiguous"
            )
        self.catalog = CapabilityCatalog(
            capabilities=tuple(
                item for manifest in manifests for item in manifest.capabilities
            )
        )
        self._bindings = MappingProxyType(
            {
                identifier: binding
                for manifest in manifests
                for identifier, binding in manifest.bindings.items()
            }
        )
        self._factories: dict[str, Callable[..., object]] = {}
        self._capabilities = {
            item.id: item for item in self.catalog.capabilities
        }
        self._parameters = {
            item.id: compile_parameters(item.parameters_schema)
            for item in self.catalog.capabilities
        }
        self._proposals = {
            key: compile_parameters(schema)
            for key, binding in self._bindings.items()
            if (schema := binding.proposal_schema) is not None
        }
        logger.info(
            "plugins.loaded",
            plugin_count=len(manifests),
            capability_count=len(self.catalog.capabilities),
        )

    @classmethod
    def from_manifests(
        cls, values: Sequence[Mapping[str, object]]
    ) -> PluginRegistry:
        return cls(
            tuple(PluginManifest.model_validate(value) for value in values)
        )

    @classmethod
    def discover(cls) -> PluginRegistry:
        """Loads explicitly deployed packages and quarantines unreadable dependencies."""
        enabled = _deployment_selection(
            environ.get("GALADRIL_PLUGIN_ALLOWLIST", "*")
        )
        if enabled is not None and not enabled:
            return cls(())
        # Isolated Python ignores PYTHONPATH. Only the read-only operator
        # distribution may extend the namespace, after the host's imports.
        # Do not process .pth files or import a namespace initializer.
        namespace = _DISTRIBUTION / "galadril_plugins"
        if namespace.is_dir() and str(_DISTRIBUTION) not in sys.path:
            if (namespace / "__init__.py").exists():
                raise ValueError("Expected a plugin namespace distribution")
            sys.path.append(str(_DISTRIBUTION))
        manifests: dict[str, PluginManifest] = {}
        unavailable: dict[str, UnavailablePlugin] = {}
        try:
            root = files("galadril_plugins")
        except ModuleNotFoundError as error:
            if error.name != "galadril_plugins":
                raise
            if enabled:
                raise ValueError(
                    "Plugin deployment allowlist names unavailable packages"
                ) from None
            return cls(())
        for directory in sorted(root.iterdir(), key=lambda path: path.name):
            identifier = directory.name
            if enabled is not None and identifier not in enabled:
                continue
            resource = directory.joinpath("plugin.json")
            if not directory.is_dir() or not resource.is_file():
                continue
            if len(manifests) + len(unavailable) >= _MAX_DEPLOYED_PLUGINS:
                raise ValueError("Plugin inventory exceeds limit")
            try:
                manifests[identifier] = _read_manifest(resource, identifier)
            except Exception as error:
                unavailable[identifier] = UnavailablePlugin(
                    "manifest", type(error).__name__
                )
        if enabled is not None and enabled.difference(manifests, unavailable):
            raise ValueError(
                "Plugin deployment allowlist names unavailable packages"
            )

        registry = cls(_resolve_deployment(manifests, unavailable))
        for identifier, fault in unavailable.items():
            registry.mark_unavailable(
                identifier, stage=fault.stage, error_type=fault.error_type
            )
        return registry

    @property
    def unavailable(self) -> Mapping[str, UnavailablePlugin]:
        return MappingProxyType(self._unavailable)

    def mark_unavailable(
        self, plugin: str, *, stage: str, error_type: str
    ) -> None:
        """Quarantines an entire plugin so partially loaded siblings cannot execute."""
        pending = [(plugin, UnavailablePlugin(stage, error_type))]
        while pending:
            identifier, fault = pending.pop()
            if identifier in self._unavailable:
                continue
            self._unavailable[identifier] = fault
            self._manifests.pop(identifier, None)
            for dependent in self._manifests.values():
                if identifier in dependent.requires or any(
                    required.startswith(identifier + ".")
                    for capability in dependent.capabilities
                    for required in capability.compatibility.requires
                ):
                    pending.append(
                        (
                            dependent.id,
                            UnavailablePlugin(
                                "dependency", "DependencyUnavailable"
                            ),
                        )
                    )
            with trace.get_tracer("galadril.plugins").start_as_current_span(
                "plugin.unavailable",
                attributes={
                    "plugin.id": identifier,
                    "plugin.stage": fault.stage,
                },
                record_exception=False,
                set_status_on_exception=False,
            ) as span:
                span.set_status(StatusCode.ERROR)
                logger.warning(
                    "plugin.unavailable",
                    plugin_id=identifier,
                    stage=fault.stage,
                    error_type=fault.error_type,
                )
        available = {
            item.id
            for manifest in self._manifests.values()
            for item in manifest.capabilities
        }
        self.catalog = CapabilityCatalog(
            capabilities=tuple(
                item
                for item in self.catalog.capabilities
                if item.id in available
            )
        )
        self._capabilities = {
            key: value
            for key, value in self._capabilities.items()
            if key in available
        }
        self._bindings = MappingProxyType(
            {
                key: value
                for key, value in self._bindings.items()
                if key in available
            }
        )
        self._parameters = {
            key: value
            for key, value in self._parameters.items()
            if key in available
        }
        self._proposals = {
            key: value
            for key, value in self._proposals.items()
            if key in available
        }
        self._factories = {
            path: factory
            for path, factory in self._factories.items()
            if path.split(".")[1] not in self._unavailable
        }

    def _collect[T](
        self, stage: str, collect: Callable[[PluginManifest], Sequence[T]]
    ) -> tuple[T, ...]:
        loaded: list[tuple[str, Sequence[T]]] = []
        for manifest in tuple(self._manifests.values()):
            if manifest.id in self._unavailable:
                continue
            try:
                values = collect(manifest)
            except Exception as error:
                self.mark_unavailable(
                    manifest.id, stage=stage, error_type=type(error).__name__
                )
            else:
                loaded.append((manifest.id, values))
        return tuple(
            value
            for identifier, values in loaded
            if identifier not in self._unavailable
            for value in values
        )

    def services(self) -> tuple[tuple[str, str], ...]:
        """Lists deployable services without loading executable factories."""
        return tuple(
            (manifest.id, name)
            for manifest in self._manifests.values()
            for name in manifest.services
        )

    def _installed_manifest(
        self, plugin_id: str, version: str
    ) -> PluginManifest:
        manifest = self._manifests.get(plugin_id)
        if manifest is None or manifest.version != version:
            raise ValueError("Plugin version unavailable")
        return manifest

    def model_step(
        self,
        plugin_id: str,
        version: str,
        slot: str,
        *,
        step: str,
        input_from: tuple[str, ...],
        transfer_symbol: str,
    ) -> PipelineStep:
        """Build a native model step for an installed release without importing code."""
        return self._installed_manifest(plugin_id, version).model_step(
            slot,
            step=step,
            input_from=input_from,
            transfer_symbol=transfer_symbol,
        )

    def handler(
        self,
        scope: PluginScope,
        step: PipelineStep,
        *,
        selected_ids: tuple[str, ...] | None = None,
    ) -> StepHandler:
        capability = next(
            (
                item
                for item in self.catalog.capabilities
                if item.id == step.capability_id
            ),
            None,
        )
        if (
            capability is None
            or capability.step_type != step.type.value
            or CapabilityTarget.PIPELINE not in capability.targets
        ):
            raise ValueError("Unknown or incompatible pipeline capability")
        if capability.id in self._proposals:
            raise ValueError("Capability requires the isolated proposal runner")

        selected = frozenset(
            selected_ids if selected_ids is not None else (capability.id,)
        )
        self._validate_selection(capability, selected, model=step.model)
        self._validate_reference(capability.id, step.capability_version)
        validate_plugin_step(step, capability, self.catalog.capabilities)
        validate_parameters(
            self._parameters[capability.id], step.params.model_extra or {}
        )
        path = self._bindings[capability.id].pipeline
        if path is None:
            raise ValueError("Pipeline capability has no execution binding")
        factory = self._factory(path)
        snapshot = step.model_copy(deep=True)
        delegate = cast(HandlerFactory, factory)(scope, handler_step(snapshot))
        if not callable(getattr(delegate, "execute", None)):
            raise ValueError("Plugin factory did not return a step handler")
        return _ScopedHandler(
            scope, snapshot, delegate, self._admission(capability)
        )

    def _admission(self, capability: Capability) -> Callable[[], None]:
        """Recheck the captured deployment before each new invocation."""

        def admit() -> None:
            if self._capabilities.get(capability.id) is not capability:
                raise PluginExecutionError("Plugin capability unavailable")

        return admit

    def proposal_contract(
        self, identifier: str, version: str
    ) -> ProposalContract:
        """Resolve an installed proposal without importing or executing code."""
        capability = self._validate_reference(identifier, version)
        binding = self._bindings[capability.id]
        if binding.proposal is None:
            raise ValueError("Pipeline capability is not a proposal")
        return ProposalContract(
            binding.proposal,
            self._parameters[capability.id],
            self._proposals[capability.id],
            self._admission(capability),
        )

    def _factory(self, path: str) -> Callable[..., object]:
        cached = self._factories.get(path)
        if cached is not None:
            return cached
        delegate = _load(path)
        owner = path.split(".", 2)[1]
        installed = self._manifests[owner]

        def factory(*args: object, **kwargs: object) -> object:
            if self._manifests.get(owner) is not installed:
                raise PluginExecutionError("Plugin capability unavailable")
            return delegate(*args, **kwargs)

        self._factories[path] = factory
        return factory

    def _validate_selection(
        self,
        capability: Capability,
        selected: frozenset[str],
        *,
        model: str | None,
    ) -> None:
        """Dependencies select other blocks without replacing their model choices."""
        if (
            capability.compatibility.allowed_models
            and model not in capability.compatibility.allowed_models
        ):
            raise ValueError("Capability does not support the selected model")
        pending = [capability]
        visited: set[str] = set()
        while pending:
            item = pending.pop()
            if item.id in visited:
                continue
            if (
                item.id not in selected
                or CapabilityTarget.PIPELINE not in item.targets
            ):
                raise ValueError(
                    "Capability dependencies must be explicitly selected"
                )
            visited.add(item.id)
            for identifier in item.compatibility.requires:
                dependency = self._capabilities.get(identifier)
                if dependency is None:
                    raise ValueError("Capability dependency is unavailable")
                pending.append(dependency)

    def _validate_reference(
        self, identifier: str, version: str | None
    ) -> Capability:
        capability = self._capabilities.get(identifier)
        if (
            capability is None
            or CapabilityTarget.PIPELINE not in capability.targets
        ):
            raise ValueError("Unknown pipeline capability")
        if version is not None and capability.plugin_version != version:
            raise ValueError("Pipeline capability version is unavailable")
        return capability

    def validate_builtin(self, item: Source | PipelineStep) -> bool:
        """Native IDs use the shipped catalog and never resolve executable plugin imports."""
        identifier = item.capability_id
        if identifier is None or not identifier.startswith("core."):
            return False
        capability = next(
            (
                entry
                for entry in builtin_catalog().capabilities
                if entry.id == identifier
            ),
            None,
        )
        if capability is None or (
            item.capability_version is not None
            and capability.plugin_version != item.capability_version
        ):
            raise ValueError("Native capability is unavailable")
        expected = "source" if isinstance(item, Source) else item.type.value
        if capability.step_type != expected:
            raise ValueError("Incompatible native capability")
        if isinstance(item, PipelineStep):
            validate_parameters(
                compile_parameters(capability.parameters_schema),
                item.params.model_extra or {},
            )
        return True

    def validate_input(
        self, identifier: str, source: Source | None = None
    ) -> None:
        if source is not None and self.validate_builtin(source):
            return
        capability = self._validate_reference(
            identifier, source.capability_version if source else None
        )
        if capability.kind is not CapabilityKind.INPUT:
            raise ValueError("Unknown input capability")
        if source is not None:
            parameters = source.model_dump(
                mode="json",
                exclude={"id", "capability_id", "capability_version"},
                exclude_none=True,
            )
            validate_parameters(self._parameters[identifier], parameters)

    def validate_pipeline(
        self,
        definition: Mapping[str, object],
        *,
        plugin_id: str | None = None,
        plugin_version: str | None = None,
    ) -> None:
        """Checks authoring choices without importing another runtime's clients."""
        if not set(definition).issubset(
            {"name", "version", "sources", "pipeline", "editor"}
        ):
            raise ValueError("Pipeline definitions cannot configure services")
        pipeline = PipelineConfig.model_validate(definition)
        items: tuple[Source | PipelineStep, ...] = (
            *pipeline.sources,
            *pipeline.pipeline,
        )
        for item in items:
            if item.capability_id is None:
                continue
            capability = self._capabilities.get(item.capability_id)
            if (
                capability is not None
                and (
                    "x-galadril-resource-binding"
                    in capability.parameters_schema
                    or capability.id in self._proposals
                )
                and item.capability_version is None
            ):
                raise ValueError(
                    "Published binding requires a capability version"
                )
        selected = frozenset(
            item.capability_id for item in items if item.capability_id
        )
        if plugin_id is not None or plugin_version is not None:
            if plugin_id is None or plugin_version is None:
                raise ValueError("Plugin pipeline requires a pinned release")
            owner = self._installed_manifest(plugin_id, plugin_version)
            validate_model_pipeline(pipeline, (owner,))
        else:
            owners = {
                item.plugin_id
                for item in self.catalog.capabilities
                if item.id in selected and item.plugin_id is not None
            }
            declared = [
                manifest
                for manifest in self._manifests.values()
                if manifest.id in owners and manifest.model_requirements
            ]
            if declared:
                validate_model_pipeline(pipeline, declared)
        for source in pipeline.sources:
            if source.capability_id:
                self.validate_input(source.capability_id, source)
                if self.validate_builtin(source):
                    continue
                capability = self._capabilities[source.capability_id]
                self._validate_selection(capability, selected, model=None)
        contracts = {
            identifier: contract
            for package in self.ontology_packages()
            for identifier, contract in cast(
                dict[str, dict[str, JsonValue]], package["contracts"]
            ).items()
        }
        for step in pipeline.pipeline:
            contract = contracts.get(step.capability_id or "")
            if (
                contract
                and contract.get("mode") == "required"
                and not step.ontology_required
            ):
                raise ValueError(
                    "Capability requires an explicit ontology binding"
                )
            if step.capability_id:
                if self.validate_builtin(step):
                    continue
                capability = self._validate_reference(
                    step.capability_id, step.capability_version
                )
                if capability.step_type != step.type.value:
                    raise ValueError("Incompatible pipeline capability")
                self._validate_selection(capability, selected, model=step.model)
                validate_plugin_step(
                    step, capability, self.catalog.capabilities
                )
                parameters = step.params.model_extra or {}
                if capability.id in self._proposals:
                    if (
                        provider := scientific_provider(capability)
                    ) is not None:
                        provider.validate_step(step)
                    if step.model is not None or step.artifact_path is not None:
                        raise ValueError(
                            "Proposal cannot configure a model artifact"
                        )
                    parameters = {
                        name: value
                        for name, value in _JSON_OBJECT.validate_python(
                            parameters, strict=True
                        ).items()
                        if name not in _PROPOSAL_AUTHORIZATION_PARAMETERS
                    }
                validate_parameters(self._parameters[capability.id], parameters)

    def ontology_packages(self) -> list[dict[str, JsonValue]]:
        """Reads bounded package data without importing plugin implementations."""
        from galadril_plugin_sdk.ontologies import GolSource, OntologyPackage

        result: list[dict[str, JsonValue]] = []
        identifiers: set[str] = set()
        total = 0
        for manifest in self._manifests.values():
            for package in manifest.ontologies:
                # Optional integrations have a separate package so their owning plugin can still load.
                if any(
                    (dependency := self._manifests.get(identifier)) is None
                    or dependency.version != version
                    for identifier, version in package.requires_plugins.items()
                ):
                    continue
                if len(result) >= 32 or package.id in identifiers:
                    raise ValueError("Invalid ontology package identity")
                if not set(package.contracts).issubset(
                    {item.id for item in manifest.capabilities}
                ):
                    raise ValueError("Unknown ontology capability")
                sources: list[GolSource] = []
                for path in package.files:
                    data = (
                        files(f"galadril_plugins.{manifest.id}")
                        .joinpath(path)
                        .read_bytes()
                    )
                    total += len(data)
                    if total > 2 * 1024 * 1024:
                        raise ValueError(
                            "Ontology package inventory exceeds limit"
                        )
                    sources.append(
                        GolSource(path=path, text=data.decode("utf-8"))
                    )
                view = OntologyPackage(
                    id=package.id,
                    name=package.name,
                    version=package.version,
                    files=tuple(sources),
                    requires_plugins=package.requires_plugins,
                    contracts=package.contracts,
                    bindings=package.bindings,
                )
                identifiers.add(package.id)
                result.append(
                    {
                        **view.model_dump(mode="json"),
                        "plugin_id": manifest.id,
                        "plugin_version": manifest.version,
                    }
                )
        return result

    def document_templates(self) -> list[dict[str, JsonValue]]:
        """Templates are immutable package data selected only by trusted manifests."""
        from galadril_plugin_sdk.document_templates import TemplateDraft

        result: list[dict[str, JsonValue]] = []
        total = 0
        for manifest in self._manifests.values():
            for resource in manifest.document_templates:
                data = (
                    files(f"galadril_plugins.{manifest.id}")
                    .joinpath(resource)
                    .read_bytes()
                )
                total += len(data)
                if total > 2 * 1024 * 1024 or len(result) >= 128:
                    raise ValueError(
                        "Packaged template inventory exceeds limit"
                    )
                template = TemplateDraft.model_validate_json(data).model_copy(
                    update={
                        "scope": "plugin",
                        "plugin": str(manifest.id),
                        "id": None,
                        "project": None,
                    }
                )
                if template.execution_context is not None and not any(
                    context.id == template.execution_context
                    for capability in manifest.capabilities
                    for context in capability.execution_profile.contexts
                ):
                    raise ValueError(
                        "Template execution context is unavailable"
                    )
                result.append(
                    {
                        "plugin_id": str(manifest.id),
                        "plugin_version": manifest.version,
                        "key": resource,
                        "execution_context": template.execution_context,
                        "template": template.wire(),
                    }
                )
        return result

    def skills(self) -> tuple[PackagedSkill, ...]:
        return self._collect("skills", self._skills)

    @staticmethod
    def _skills(manifest: PluginManifest) -> tuple[PackagedSkill, ...]:
        result: list[PackagedSkill] = []
        for capability in manifest.capabilities:
            binding = manifest.bindings[capability.id]
            path = binding.skill
            if path is not None:
                package = files("galadril_plugins").joinpath(manifest.id)
                parts = [
                    package.joinpath(resource).read_text(encoding="utf-8")
                    for resource in (path, *binding.skill_references)
                ]
                instructions = "\n\n".join(parts)
                if (
                    not all(part.strip() for part in parts)
                    or len(instructions.encode()) > 32768
                ):
                    raise ValueError("Packaged Skill exceeds limit or is empty")
                result.append(
                    PackagedSkill(
                        capability,
                        instructions,
                        parts[0] if binding.skill_references else None,
                    )
                )
        return tuple(result)

    def mcp_provider(
        self, identifier: str, version: str, *, workspace: bool
    ) -> object:
        """Resolve only a pinned, installed MCP capability selected by the operator."""
        capability = self._capabilities.get(identifier)
        binding = self._bindings.get(identifier)
        if (
            capability is None
            or capability.kind is not CapabilityKind.MCP
            or capability.plugin_version != version
            or binding is None
            or binding.mcp_provider is None
        ):
            raise PluginServiceUnavailableError("Unavailable MCP provider")
        return self._factory(binding.mcp_provider)(workspace=workspace)

    def registered_mcp_capabilities(self) -> tuple[Capability, ...]:
        """Publishes Registry-only metadata without loading any plugin module."""
        capabilities: list[Capability] = []
        for item in self.catalog.capabilities:
            if self._bindings[item.id].mcp is None:
                continue
            capability = item.model_copy(deep=True)
            requirements = RegistryMcpRequirements.model_validate(
                capability.parameters_schema.get("x-galadril-mcp")
            )
            capability.parameters_schema["x-galadril-mcp"] = {
                "resource": requirements.resource,
                "scopes": list(requirements.scopes),
                "binding": "registry",
            }
            capabilities.append(capability)
        return tuple(capabilities)

    def toolsets(self) -> tuple[tuple[Capability, Callable[[], object]], ...]:
        return self._collect("tools", self._toolsets)

    def _toolsets(
        self, manifest: PluginManifest
    ) -> tuple[tuple[Capability, Callable[[], object]], ...]:
        return tuple(
            (capability, cast(Callable[[], object], self._factory(path)))
            for capability in manifest.capabilities
            if (path := manifest.bindings[capability.id].scribe) is not None
        )

    def models(self) -> tuple[tuple[Capability, Callable[..., object]], ...]:
        return self._collect("models", self._models)

    def _models(
        self, manifest: PluginManifest
    ) -> tuple[tuple[Capability, Callable[..., object]], ...]:
        return tuple(
            (capability, self._factory(path))
            for capability in manifest.capabilities
            if CapabilityTarget.SCRIBE in capability.targets
            and capability.kind is CapabilityKind.MODEL
            and (path := manifest.bindings[capability.id].model) is not None
        )

    def service(self, plugin: str, name: str) -> ServiceFactory:
        """Resolve a Python service from the available deployment inventory."""
        path = self._service_binding(plugin, name)
        if isinstance(path, NativeService):
            raise PluginServiceUnavailableError(
                "Launch the native service through its packaged deployment"
            )
        return self._factory(path)

    def native_command(self, plugin: str, name: str) -> tuple[str, ...] | None:
        """Keep deployment commands unavailable to tenant-authored pipelines."""
        binding = self._service_binding(plugin, name)
        return binding.command if isinstance(binding, NativeService) else None

    def _service_binding(self, plugin: str, name: str) -> str | NativeService:
        """Resolve only services owned by an available packaged manifest."""
        manifest = self._manifests.get(plugin)
        binding = manifest.services.get(name) if manifest is not None else None
        if binding is None:
            raise PluginServiceUnavailableError("Unknown plugin service")
        return binding
