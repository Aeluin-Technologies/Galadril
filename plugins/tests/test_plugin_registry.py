"""Deployment registry discovery and host-owned command admission."""

import asyncio
import json
import sys
from collections.abc import Mapping
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime import registry as module
from galadril_plugin_runtime.registry import (
    PluginExecutionError,
    UnavailablePlugin,
)
from galadril_plugin_sdk import (
    MarketplaceDescriptor,
    PluginManifest,
    PluginScope,
)
from galadril_plugin_sdk.approval import bind_ontology
from galadril_plugin_sdk.contracts import HandlerFactory, StepHandler
from pydantic import JsonValue, TypeAdapter


def _manifest(
    identifier: str, *, requires: Mapping[str, JsonValue] | None = None
) -> dict[str, JsonValue]:
    return {
        "id": identifier,
        "version": "1.0.0",
        "requires": dict(requires or {}),
        "capabilities": [
            {
                "id": f"{identifier}.algorithm.count",
                "plugin_id": identifier,
                "plugin_version": "1.0.0",
                "kind": "algorithm",
                "targets": ["pipeline"],
                "step_type": "algorithm",
                "name": "Count",
                "description": "Count matching records",
                "parameters_schema": {"type": "object"},
            }
        ],
        "bindings": {
            f"{identifier}.algorithm.count": {
                "pipeline": f"galadril_plugins.{identifier}.pipeline.Factory",
            }
        },
    }


def test_plugin_model_requirements_declare_only_unique_logical_slots() -> None:
    manifest = _manifest("geometry")
    slot: dict[str, JsonValue] = {"slot": "count", "capability": "scientific"}
    manifest["model_requirements"] = [slot]
    parsed = PluginManifest.model_validate(manifest)
    assert parsed.model_requirements[0].slot == "count"
    manifest["model_requirements"] = [slot, slot]
    with pytest.raises(ValueError):
        PluginManifest.model_validate(manifest)
    manifest["model_requirements"] = [
        slot | {"endpoint": "https://example.org"}
    ]
    with pytest.raises(ValueError):
        PluginManifest.model_validate(manifest)


_PROPOSAL_ID = "geometry.algorithm.count"
_PROPOSAL_FUNCTION = "galadril_plugins.geometry.projection.propose"


def _model_registry() -> PluginRegistry:
    manifest = _manifest("geometry")
    manifest["model_requirements"] = [
        {"slot": "count", "capability": "scientific"}
    ]
    return PluginRegistry.from_manifests([manifest])


def _model_definition(step: dict[str, JsonValue]) -> dict[str, object]:
    return {
        "name": "geometry",
        "sources": [
            {"id": "input", "match_pattern": ".*", "schema_path": "text.avsc"}
        ],
        "pipeline": [step],
    }


def test_logical_model_step_uses_the_installed_manifest_without_loading_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(_path: str) -> object:
        pytest.fail("A logical requirement must never load a factory")

    monkeypatch.setattr(module, "_load", refuse)
    registry = _model_registry()

    def build(version: str, slot: str) -> PipelineStep:
        return registry.model_step(
            "geometry",
            version,
            slot,
            step="measure",
            input_from=("input",),
            transfer_symbol="geometry::Observation",
        )

    with pytest.raises(ValueError):
        build("2.0.0", "count")
    with pytest.raises(ValueError):
        build("1.0.0", "unknown")
    step = build("1.0.0", "count")
    assert step.type is StepType.INFERENCE
    assert step.ontology_required and step.model_requirement is not None
    assert step.model_requirement.slot == "count"
    assert step.model_requirement.capability == "scientific"
    assert step.params.model_extra == {
        "gol_transfer_symbol_key": "geometry::Observation"
    }
    assert step.model is step.artifact_path is step.capability_id is None
    projected = step.model_dump(mode="json", exclude_none=True)
    registry.validate_pipeline(
        _model_definition(projected),
        plugin_id="geometry",
        plugin_version="1.0.0",
    )
    changes: tuple[dict[str, JsonValue], ...] = (
        {"model_requirement": {"slot": "count", "capability": "forecast"}},
        {"model_requirement": {"slot": "other", "capability": "scientific"}},
        {"model_requirement": None, "model": "direct"},
        {"artifact_path": "local"},
        {
            "params": {
                "gol_transfer_symbol_key": "x",
                "endpoint": "https://external.example",
            }
        },
    )
    for changed in changes:
        with pytest.raises(ValueError):
            registry.validate_pipeline(
                _model_definition(projected | changed),
                plugin_id="geometry",
                plugin_version="1.0.0",
            )
    registry.mark_unavailable(
        "geometry", stage="operator", error_type="Disabled"
    )
    with pytest.raises(ValueError):
        build("1.0.0", "count")
    with pytest.raises(ValueError):
        registry.validate_pipeline(
            _model_definition(projected),
            plugin_id="geometry",
            plugin_version="1.0.0",
        )


def test_plugin_model_overrides_are_rejected_before_authoring_and_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(_path: str) -> object:
        pytest.fail("Unexpected executable import")

    monkeypatch.setattr(module, "_load", refuse)
    registry = _model_registry()
    step: dict[str, JsonValue] = {
        "step": "count",
        "input_from": ["input"],
        "type": "algorithm",
        "capability_id": _PROPOSAL_ID,
        "capability_version": "1.0.0",
    }
    registry.validate_pipeline(_model_definition(step))
    fields: tuple[dict[str, JsonValue], ...] = (
        {"model": "external"},
        {"artifact_path": "private"},
        {"params": {"model": "direct"}},
        {"params": {"provider": "private"}},
        {"params": {"config": {"api_key": "forbidden"}}},
    )
    for field in fields:
        invalid = step | field
        with pytest.raises(ValueError):
            registry.validate_pipeline(_model_definition(invalid))
        with pytest.raises(ValueError):
            registry.handler(
                PluginScope("tenant", "pipeline", "revision"),
                PipelineStep.model_validate(invalid),
            )


def test_legacy_compatibility_cannot_select_an_executable_model() -> None:
    original = PluginManifest.model_validate(_manifest("geometry"))
    capability = original.capabilities[0]
    allowed = (
        "whisper",
        "core.model.whisper",
        "vendor/model",
        "https://external.example",
    )
    updated = capability.model_copy(
        update={
            "compatibility": capability.compatibility.model_copy(
                update={"allowed_models": allowed}
            )
        }
    )
    registry = PluginRegistry(
        (original.model_copy(update={"capabilities": (updated,)}),)
    )
    for model in allowed:
        with pytest.raises(ValueError):
            registry.validate_pipeline(
                _model_definition(
                    {
                        "step": "count",
                        "input_from": ["input"],
                        "type": "algorithm",
                        "capability_id": _PROPOSAL_ID,
                        "model": model,
                    }
                )
            )


def test_legacy_compatibility_label_stays_at_the_admission_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = PluginManifest.model_validate(_manifest("catalog"))
    capability = original.capabilities[0]
    legacy = capability.model_copy(
        update={
            "compatibility": capability.compatibility.model_copy(
                update={"allowed_models": ("model-a",)}
            )
        }
    )
    registry = PluginRegistry(
        (original.model_copy(update={"capabilities": (legacy,)}),)
    )
    seen: list[str | None] = []

    class Handler:
        async def execute(
            self, command: PipelineCommand, step: PipelineStep
        ) -> dict[str, JsonValue]:
            seen.append(step.model)
            return command.payload

    def factory(scope: PluginScope, step: PipelineStep) -> Handler:
        seen.append(step.model)
        return Handler()

    def load(path: str) -> HandlerFactory:
        return factory

    monkeypatch.setattr(module, "_load", load)
    step = _step().model_copy(update={"model": "model-a"})
    scope = PluginScope("tenant_a", "pipeline_a", "revision_a")
    handler = registry.handler(scope, step)
    assert asyncio.run(handler.execute(_command(), step)) == {"count": 3}
    assert seen == [None, None]
    with pytest.raises(ValueError):
        registry.handler(scope, step.model_copy(update={"model": "model-b"}))


def test_plugin_authoring_rechecks_slot_ownership_and_native_step_type() -> (
    None
):
    registry = _model_registry()
    plugin: dict[str, JsonValue] = {
        "step": "count",
        "input_from": ["input"],
        "type": "algorithm",
        "capability_id": _PROPOSAL_ID,
        "capability_version": "1.0.0",
    }
    native = registry.model_step(
        "geometry",
        "1.0.0",
        "count",
        step="project",
        input_from=("count",),
        transfer_symbol="geometry::Observation",
    ).model_dump(mode="json", exclude_none=True)
    definition = _model_definition(plugin)
    registry.validate_pipeline({**definition, "pipeline": [plugin, native]})
    changes: tuple[dict[str, JsonValue], ...] = (
        {"model_requirement": {"slot": "count", "capability": "forecast"}},
        {"model_requirement": None, "model": "whisper"},
        {"model_requirement": None, "capability_id": "core.model.whisper"},
    )
    for changed in changes:
        with pytest.raises(ValueError):
            registry.validate_pipeline(
                {**definition, "pipeline": [plugin, native | changed]}
            )


def _proposal_manifest() -> dict[str, JsonValue]:
    manifest = _manifest("geometry")
    capabilities = manifest["capabilities"]
    assert isinstance(capabilities, list)
    (capability,) = capabilities
    assert isinstance(capability, dict)
    capability["parameters_schema"] = {
        "type": "object",
        "properties": {"factor": {"type": "integer", "minimum": 1}},
        "required": ["factor"],
        "additionalProperties": False,
    }
    manifest["bindings"] = {
        _PROPOSAL_ID: {
            "proposal": _PROPOSAL_FUNCTION,
            "proposal_schema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
                "additionalProperties": False,
            },
        }
    }
    return manifest


def test_scientific_proposal_requires_exact_projection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manifest = _proposal_manifest()
    capabilities = manifest["capabilities"]
    assert isinstance(capabilities, list)
    (capability,) = capabilities
    assert isinstance(capability, dict)
    capability["parameters_schema"] = {
        "type": "object",
        "additionalProperties": False,
        "x-galadril-science": {
            "operation": "diagnose",
            "ontology_id": "geometry.core",
            "target": "Count",
        },
    }
    manifest["ontologies"] = [
        {
            "id": "geometry.core",
            "name": "Geometry",
            "version": "1.0.0",
            "files": ["geometry.gol"],
            "contracts": {
                _PROPOSAL_ID: {
                    "mode": "required",
                    "targets": ["geometry.core::Count"],
                }
            },
        }
    ]
    (tmp_path / "geometry.gol").write_text(
        'ontology geometry.core version "1.0.0" { entity Count { field n: u64; } }',
        encoding="utf-8",
    )

    def package(_name: str) -> Path:
        return tmp_path

    monkeypatch.setattr(module, "files", package)
    registry = PluginRegistry.from_manifests([manifest])
    step = TypeAdapter(dict[str, JsonValue]).validate_python(
        PluginManifest.model_validate(manifest)
        .scientific_step(_PROPOSAL_ID, step="measure", input_from=("input",))
        .model_dump(mode="json", exclude_none=True)
    )
    registry.validate_pipeline(_model_definition(step))
    rejected: tuple[dict[str, JsonValue], ...] = (
        {},
        {"gol_transfer_symbol_key": "geometry.core::Other"},
        {
            "gol_transfer_symbol_key": "geometry.core::Count",
            "retry_policy": {"max_retries": 1},
        },
    )
    for params in rejected:
        with pytest.raises(ValueError, match="Scientific step"):
            registry.validate_pipeline(
                _model_definition({**step, "params": params})
            )


def test_proposal_resolves_only_the_exact_version_and_closed_shapes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = PluginRegistry.from_manifests([_proposal_manifest()])

    def refuse(_path: str) -> object:
        pytest.fail("Resolving a proposal imported its implementation")

    monkeypatch.setattr(module, "_load", refuse)
    with pytest.raises(ValueError, match="version"):
        registry.proposal_contract(_PROPOSAL_ID, "2.0.0")
    contract = registry.proposal_contract(_PROPOSAL_ID, "1.0.0")
    assert contract.path == _PROPOSAL_FUNCTION
    with pytest.raises(ValueError, match="parameters"):
        contract.validate_parameters(
            {"factor": 3, "endpoint": "http://private"}
        )
    contract.validate_parameters({"factor": 3})
    with pytest.raises(ValueError, match="parameters"):
        contract.validate_output({"count": 6, "destination": "kafka"})
    assert contract.validate_output({"count": 6}) == {"count": 6}


def test_quarantine_invalidates_previously_resolved_factory_without_erasing_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = PluginRegistry.from_manifests([_proposal_manifest()])
    contract = registry.proposal_contract(_PROPOSAL_ID, "1.0.0")

    def refuse(_path: str) -> object:
        pytest.fail("A revoked proposal must never import its implementation")

    monkeypatch.setattr(module, "_load", refuse)
    registry.mark_unavailable(
        "geometry", stage="operator", error_type="Disabled"
    )
    with pytest.raises(PluginExecutionError, match="unavailable"):
        contract.load_factory()
    assert contract.path == _PROPOSAL_FUNCTION
    with pytest.raises(ValueError, match="Unknown"):
        registry.proposal_contract(_PROPOSAL_ID, "1.0.0")


def test_authoring_and_factory_paths_keep_proposal_capability_separate() -> (
    None
):
    registry = PluginRegistry.from_manifests([_proposal_manifest()])
    step: dict[str, JsonValue] = {
        "step": "translate",
        "type": "algorithm",
        "input_from": ["input"],
        "capability_id": _PROPOSAL_ID,
        "params": {
            "factor": 1,
            "gol_transfer_symbol_key": "documents.workbench::Document",
        },
    }
    definition = {
        "name": "Proposal",
        "sources": [
            {"id": "input", "match_pattern": ".*", "schema_path": "text.avsc"}
        ],
        "pipeline": [step],
    }
    with pytest.raises(ValueError, match="requires a capability version"):
        registry.validate_pipeline(definition)
    step["capability_version"] = "1.0.0"
    registry.validate_pipeline(definition)
    with pytest.raises(ValueError, match="isolated proposal runner"):
        registry.handler(
            PluginScope("tenant", "pipeline", "revision"),
            PipelineStep.model_validate(step),
        )


def _write_manifest(
    root: Path,
    directory: str,
    *,
    identifier: str | None = None,
    requires: Mapping[str, JsonValue] | None = None,
) -> Path:
    manifest = module.PluginManifest.model_validate(
        _manifest(identifier or directory, requires=requires)
    )
    package = root / directory
    package.mkdir()
    resource = package / "plugin.json"
    resource.write_text(manifest.model_dump_json(), encoding="utf-8")
    return resource


@pytest.fixture
def packaged_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    def files(package: str) -> Path:
        assert package == "galadril_plugins"
        return tmp_path

    monkeypatch.setattr(module, "files", files)
    return tmp_path


def test_isolated_host_discovers_only_the_operator_namespace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    namespace = tmp_path / "galadril_plugins"
    namespace.mkdir()
    _write_manifest(namespace, "mounted")
    initializer = namespace / "__init__.py"
    initializer.write_text("raise AssertionError()", encoding="utf-8")
    monkeypatch.setattr(module, "_DISTRIBUTION", tmp_path)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.delitem(sys.modules, "galadril_plugins", raising=False)
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "mounted")
    with pytest.raises(ValueError, match="namespace distribution"):
        PluginRegistry.discover()
    assert str(tmp_path) not in sys.path
    initializer.unlink()
    for _ in range(2):
        catalog = PluginRegistry.discover().catalog
        assert [item.plugin_id for item in catalog.capabilities] == ["mounted"]
    assert sys.path.count(str(tmp_path)) == 1


def test_discovery_reads_at_most_the_manifest_limit_plus_one(
    monkeypatch: pytest.MonkeyPatch, packaged_root: Path
) -> None:
    resource = _write_manifest(packaged_root, "complete")
    contents = resource.read_bytes().ljust(262_144, b" ")
    oversized = _write_manifest(packaged_root, "oversized")
    reads: list[tuple[str, int | None]] = []

    class ManifestStream(BytesIO):
        def __init__(self, path: Path, data: bytes) -> None:
            super().__init__(data)
            self.plugin = path.parent.name

        def read(self, size: int | None = -1, /) -> bytes:
            reads.append((self.plugin, size))
            return super().read(size)

    def open_manifest(path: Path, mode: str) -> BytesIO:
        assert mode == "rb"
        return ManifestStream(
            path, contents + b" " if path == oversized else contents
        )

    monkeypatch.setattr(Path, "open", open_manifest)
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "*")
    registry = PluginRegistry.discover()
    assert [item.plugin_id for item in registry.catalog.capabilities] == [
        "complete"
    ]
    assert registry.unavailable == {
        "oversized": UnavailablePlugin("manifest", "ValueError")
    }
    assert reads == [("complete", 262_145), ("oversized", 262_145)]


def _consumer() -> dict[str, JsonValue]:
    manifest = _manifest("consumer", requires={"provider": "1.0.0"})
    manifest["ontology_dependencies"] = {
        "inventory.items": {"plugin_id": "provider", "version": "2.0.0"}
    }
    manifest["frontend"] = {
        "consumer.algorithm.count": {
            "version": 1,
            "permission": "view",
            "actions": [],
            "entries": [{"id": "items", "kind": "page", "title": "Items"}],
            "business_context": {
                "version": 1,
                "ontology_id": "inventory.items",
                "roots": ["Item"],
                "documents": False,
                "max_nodes": 8,
            },
        }
    }
    return manifest


def _items() -> dict[str, JsonValue]:
    return {
        "id": "inventory.items",
        "name": "Inventory",
        "version": "2.0.0",
        "files": ["items.gol"],
    }


@pytest.mark.parametrize(
    "fault", ["wrong_owner", "version", "optional", "shadow"]
)
def test_external_ontology_checks_discovery_and_constructor(
    packaged_root: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    package = _items()
    publisher = _manifest("provider")
    other = _manifest("other")
    consumer = _consumer()
    if fault == "version":
        package["version"] = "2.0.1"
    if fault == "optional":
        package["requires_plugins"] = {"absent": "1.0.0"}
    if fault != "wrong_owner":
        publisher["ontologies"] = [package]
    if fault in {"wrong_owner", "shadow"}:
        other["ontologies"] = [_items()]
    dependent = _manifest("viewer", requires={"consumer": "1.0.0"})
    inventory = [consumer, other, publisher, dependent, _manifest("healthy")]
    with pytest.raises(ValueError):
        PluginRegistry.from_manifests(inventory)
    for manifest in inventory:
        directory = packaged_root / str(manifest["id"])
        directory.mkdir()
        (directory / "plugin.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "*")
    registry = PluginRegistry.discover()
    assert registry.unavailable["consumer"].stage == "dependency"
    assert registry.unavailable["viewer"].stage == "dependency"
    assert "healthy" not in registry.unavailable


def test_approval_pins_owner_release_and_package_bytes(tmp_path: Path) -> None:
    def listing(version: str) -> MarketplaceDescriptor:
        return MarketplaceDescriptor.model_validate(
            {
                "name": "Viewer",
                "publisher": "Vendor",
                "origin": "official",
                "description": "Show assets",
                "installation": {
                    "version": 1,
                    "inputs": [],
                    "outputs": [],
                    "dependencies": [
                        {
                            "capabilityId": "provider.algorithm.count",
                            "version": version,
                        }
                    ],
                },
            }
        )

    descriptor = module.PluginManifest.model_validate(_consumer())
    name = "consumer.algorithm.count"
    with pytest.raises(ValueError, match="owner release"):
        bind_ontology(descriptor, name, listing("1.2.3"))
    pin = bind_ontology(descriptor, name, listing("1.0.0"))["ontology_binding"]
    assert isinstance(pin, dict)
    provider = _manifest("provider")
    capability = "provider.algorithm.count"
    provider["ontologies"] = [_items()]
    provider["frontend"] = {
        capability: descriptor.frontend[name].model_dump(
            mode="json", by_alias=True
        )
    }
    (tmp_path / "items.gol").write_bytes(b"items")
    owner = bind_ontology(
        module.PluginManifest.model_validate(provider),
        capability,
        listing("1.0.0"),
        package=tmp_path,
    )
    assert owner["ontology_binding"] == {
        **pin,
        "source_sha256": "4d251d70863a681fb81dc443cb69ce4a6b9af4662befd661a1291f21d5d6c6bd",
    }


def test_external_ontology_has_one_exact_owner_and_no_implicit_access() -> None:
    owner = _manifest("provider")
    owner["ontologies"] = [_items()]
    consumer = _consumer()
    registry = PluginRegistry.from_manifests([consumer, owner])
    assert len(registry.catalog.capabilities) == 2
    registry.mark_unavailable(
        "provider", stage="operator", error_type="Disabled"
    )
    assert "consumer" in registry.unavailable
    invalid: tuple[dict[str, JsonValue], ...] = (
        {"requires": {}},
        {"ontologies": [_items()]},
        {"frontend": {}},
        {"requires": {"provider": "*"}},
    )
    for changes in invalid:
        with pytest.raises(ValueError):
            module.PluginManifest.model_validate({**consumer, **changes})


@pytest.mark.parametrize("dependency_first", [False, True])
def test_dependency_quarantine_is_transitive_across_package_order(
    monkeypatch: pytest.MonkeyPatch,
    packaged_root: Path,
    dependency_first: bool,
) -> None:
    healthy, healthy_dependent = "m_dependency", "h_dependent"
    broken, victim = (
        ("a_broken", "z_victim")
        if dependency_first
        else ("z_broken", "a_victim")
    )
    _write_manifest(packaged_root, healthy)
    _write_manifest(
        packaged_root, healthy_dependent, requires={healthy: "1.0.0"}
    )
    _write_manifest(packaged_root, broken, requires={healthy: "2.0.0"})
    _write_manifest(packaged_root, victim, requires={broken: "1.0.0"})
    _write_manifest(packaged_root, "x_cycle", requires={"y_cycle": "1.0.0"})
    _write_manifest(packaged_root, "y_cycle", requires={"x_cycle": "1.0.0"})
    _write_manifest(packaged_root, "mismatched", identifier="other")
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "*")

    registry = PluginRegistry.discover()
    assert [item.plugin_id for item in registry.catalog.capabilities] == [
        healthy,
        healthy_dependent,
    ]
    assert registry.unavailable == {
        broken: UnavailablePlugin("dependency", "DependencyUnavailable"),
        victim: UnavailablePlugin("dependency", "DependencyUnavailable"),
        "x_cycle": UnavailablePlugin("dependency", "DependencyCycle"),
        "y_cycle": UnavailablePlugin("dependency", "DependencyCycle"),
        "mismatched": UnavailablePlugin("manifest", "ValueError"),
    }


@pytest.mark.parametrize(
    ("selection", "reason"),
    [
        ("catalog,catalog", "Invalid plugin deployment allowlist"),
        (
            ",".join(f"plugin{index}" for index in range(33)),
            "Invalid plugin deployment allowlist",
        ),
        ("x" * 2_081, "Plugin deployment allowlist exceeds limit"),
        (
            "uninstalled",
            "Plugin deployment allowlist names unavailable packages",
        ),
    ],
)
def test_invalid_operator_selection_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    packaged_root: Path,
    selection: str,
    reason: str,
) -> None:
    _write_manifest(packaged_root, "catalog")
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", selection)
    with pytest.raises(ValueError, match=reason):
        PluginRegistry.discover()


def test_wildcard_inventory_rejects_more_than_32_manifests(
    monkeypatch: pytest.MonkeyPatch, packaged_root: Path
) -> None:
    for index in range(33):
        _write_manifest(packaged_root, f"plugin{index}")
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "*")
    with pytest.raises(ValueError, match="Plugin inventory exceeds limit"):
        PluginRegistry.discover()


def test_explicit_selection_quarantines_missing_dependencies_without_importing(
    monkeypatch: pytest.MonkeyPatch, packaged_root: Path
) -> None:
    _write_manifest(packaged_root, "library")
    _write_manifest(packaged_root, "consumer", requires={"library": "1.0.0"})
    _write_manifest(packaged_root, "independent")
    (packaged_root / "not_packaged").mkdir()

    def forbid_load(path: str) -> object:
        pytest.fail(f"Discovery attempted to load {path}")

    monkeypatch.setattr(module, "_load", forbid_load)
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "consumer,independent")
    registry = PluginRegistry.discover()

    assert tuple(item.plugin_id for item in registry.catalog.capabilities) == (
        "independent",
    )
    assert registry.unavailable == {
        "consumer": UnavailablePlugin("dependency", "DependencyUnavailable")
    }


def _step() -> PipelineStep:
    return PipelineStep(
        step="count",
        type=StepType.ALGORITHM,
        input_from=["input"],
        capability_id="catalog.algorithm.count",
        capability_version="1.0.0",
    )


def _command() -> PipelineCommand:
    return PipelineCommand.model_validate(
        {
            "correlation_id": uuid4(),
            "tenant_id": "tenant_a",
            "pipeline": "execution_a",
            "step": "count",
            "step_type": "algorithm",
            "resource_class": "cpu",
            "payload": {"count": 3},
        }
    )


def _bind(
    monkeypatch: pytest.MonkeyPatch,
    delegate: StepHandler,
    step: PipelineStep,
    execution_id: str | None,
) -> StepHandler:
    def factory(scope: PluginScope, snapshot: PipelineStep) -> StepHandler:
        return delegate

    def load(path: str) -> HandlerFactory:
        assert path == "galadril_plugins.catalog.pipeline.Factory"
        return factory

    monkeypatch.setattr(module, "_load", load)
    registry = PluginRegistry.from_manifests((_manifest("catalog"),))
    return registry.handler(
        PluginScope("tenant_a", "pipeline_a", "revision_a", execution_id), step
    )


@pytest.mark.parametrize(
    ("command_changes", "change_step", "reason"),
    [
        ({"tenant_id": "tenant_b"}, False, "tenant does not match"),
        ({"pipeline": "execution_b"}, False, "published binding"),
        ({"step": "other"}, False, "published binding"),
        ({"step_type": StepType.FILTER}, False, "published binding"),
        ({}, True, "published binding"),
    ],
)
def test_host_rejects_mismatched_command_before_plugin_code_runs(
    monkeypatch: pytest.MonkeyPatch,
    command_changes: dict[str, JsonValue],
    change_step: bool,
    reason: str,
) -> None:
    calls: list[PipelineStep] = []

    class Handler:
        async def execute(
            self, command: PipelineCommand, step: PipelineStep
        ) -> dict[str, JsonValue]:
            calls.append(step)
            return command.payload

    step = _step()
    handler = _bind(monkeypatch, Handler(), step, "execution_a")

    command = _command().model_copy(update=command_changes)
    if change_step:
        step.input_from.append("other")
    with pytest.raises(ValueError, match=reason):
        asyncio.run(handler.execute(command, step))
    assert calls == []


@pytest.mark.parametrize("execution_id", [None, "execution_a"])
def test_host_returns_results_and_sanitizes_provider_failures(
    monkeypatch: pytest.MonkeyPatch, execution_id: str | None
) -> None:
    failure = RuntimeError("private provider details")

    class Handler:
        async def execute(
            self, command: PipelineCommand, step: PipelineStep
        ) -> dict[str, JsonValue]:
            if step.input_from != ["input"]:
                raise AssertionError("Incorrect step snapshot")
            if command.attempt == 1:
                raise failure
            if command.attempt == 2:
                raise asyncio.CancelledError
            return command.payload

    step = _step()
    handler = _bind(monkeypatch, Handler(), step, execution_id)
    command = _command()

    assert asyncio.run(handler.execute(command, step)) == {"count": 3}
    with pytest.raises(
        PluginExecutionError, match="^Plugin step execution failed$"
    ) as exc:
        asyncio.run(
            handler.execute(command.model_copy(update={"attempt": 1}), step)
        )
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            handler.execute(command.model_copy(update={"attempt": 2}), step)
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
