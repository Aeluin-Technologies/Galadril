"""Deployment discovery must bind metadata to executable, tenant-owned code."""

import asyncio
from collections.abc import Callable, Mapping
from typing import Never

import pytest
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime import registry as registry_module
from galadril_plugin_runtime.worker import PluginService, serve
from galadril_plugin_sdk import PluginScope
from galadril_plugin_sdk.contracts import HandlerFactory
from pydantic import JsonValue


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate",
        "ambiguous-input",
        "namespace",
        "unbound",
        "dependency",
        "import",
        "route",
        "pipeline",
        "forward",
    ],
)
def test_invalid_bundle_fails_before_importing_code(
    mutation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    capability: dict[str, object] = {
        "id": "example.algorithm.test",
        "plugin_id": "example",
        "plugin_version": "1.0.0",
        "kind": "algorithm",
        "targets": ["pipeline"],
        "step_type": "algorithm",
        "name": "Example",
        "description": "Test registration",
        "parameters_schema": {"type": "object"},
    }
    capabilities = [capability]
    binding = {"pipeline": "galadril_plugins.example.handlers.Factory"}
    manifest: dict[str, object] = {
        "id": "example",
        "version": "1.0.0",
        "capabilities": capabilities,
        "bindings": {"example.algorithm.test": binding},
    }

    def reject_load(path: str) -> Never:
        raise AssertionError(f"Invalid manifest loaded a factory: {path}")

    monkeypatch.setattr(registry_module, "_load", reject_load)
    if mutation == "duplicate":
        capabilities.append(capability)
    elif mutation == "ambiguous-input":
        requirement = {
            "slot": "source",
            "pipeline_id": "example",
            "source_id": "documents",
        }
        manifest["ingestion_requirements"] = [requirement, requirement]
    elif mutation == "namespace":
        manifest["id"] = "other"
    elif mutation == "unbound":
        manifest["bindings"] = {}
    elif mutation == "dependency":
        manifest["requires"] = {"absent": "1.0.0"}
    elif mutation in {"route", "pipeline", "forward"}:
        capability["step_type"] = mutation
    else:
        binding["pipeline"] = "os.system"
    with pytest.raises(ValueError):
        PluginRegistry.from_manifests((manifest,))


def test_service_worker_runs_only_an_explicit_registered_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class Service:
        async def run(self, stop: asyncio.Event) -> None:
            calls.append("run")
            stop.set()

    def factory(environment: Mapping[str, str]) -> Service:
        assert environment == {"deployment": "trusted"}
        return Service()

    def load_service(path: str) -> Callable[[Mapping[str, str]], PluginService]:
        assert path == "galadril_plugins.example.listener.Service"
        return factory

    registry = PluginRegistry.from_manifests(
        (
            {
                "id": "example",
                "version": "1.0.0",
                "capabilities": [],
                "bindings": {},
                "services": {
                    "input": "galadril_plugins.example.listener.Service"
                },
            },
        )
    )

    def discover() -> PluginRegistry:
        return registry

    monkeypatch.setattr(registry_module, "_load", load_service)
    monkeypatch.setattr(PluginRegistry, "discover", discover)
    with pytest.raises(ValueError, match="Unknown plugin service"):
        asyncio.run(serve("example", "unregistered", {"deployment": "trusted"}))
    assert calls == []

    asyncio.run(serve("example", "input", {"deployment": "trusted"}))
    assert calls == ["run"]


def test_model_and_algorithm_bindings_use_registered_factories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capabilities: list[dict[str, object]] = []
    bindings: dict[str, dict[str, str]] = {}
    seen: list[str] = []

    class Handler:
        async def execute(
            self, command: PipelineCommand, step: PipelineStep
        ) -> dict[str, JsonValue]:
            return {"selected": step.capability_id or ""}

    def factory(scope: PluginScope, step: PipelineStep) -> Handler:
        seen.append(scope.tenant_id)
        return Handler()

    def load_handler(path: str) -> HandlerFactory:
        assert path == "galadril_plugins.example.handlers.Factory"
        return factory

    monkeypatch.setattr(registry_module, "_load", load_handler)
    for kind, step_type in (("model", "inference"), ("algorithm", "algorithm")):
        identifier = f"example.{kind}.custom"
        capabilities.append(
            {
                "id": identifier,
                "plugin_id": "example",
                "plugin_version": "1.0.0",
                "kind": kind,
                "targets": ["pipeline"],
                "name": kind,
                "description": "Custom execution",
                "step_type": step_type,
                "parameters_schema": {"type": "object"},
                **(
                    {"model_class": "deployment.custom"}
                    if kind == "model"
                    else {}
                ),
            }
        )
        bindings[identifier] = {
            "pipeline": "galadril_plugins.example.handlers.Factory"
        }
    manifest = {
        "id": "example",
        "version": "1.0.0",
        "capabilities": capabilities,
        "bindings": bindings,
    }
    registry = PluginRegistry.from_manifests((manifest,))
    for item in capabilities:
        step = PipelineStep.model_validate(
            {
                "step": "custom",
                "type": item["step_type"],
                "input_from": ["input"],
                "capability_id": item["id"],
            }
        )
        registry.handler(PluginScope("a", "p", "r"), step)
    assert seen == ["a", "a"]


def test_input_discovery_does_not_start_its_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts: list[str] = []

    def factory(environment: Mapping[str, str]) -> object:
        starts.append(environment["tenant"])
        return object()

    def load_listener(path: str) -> Callable[[Mapping[str, str]], object]:
        assert path == "galadril_plugins.example.listener.Service"
        return factory

    monkeypatch.setattr(registry_module, "_load", load_listener)
    manifest = {
        "id": "example",
        "version": "1.0.0",
        "capabilities": [
            {
                "id": "example.input.custom",
                "plugin_id": "example",
                "plugin_version": "1.0.0",
                "kind": "input",
                "targets": ["pipeline"],
                "step_type": "source",
                "name": "Custom input",
                "description": "A separately deployed listener",
                "parameters_schema": {"type": "object"},
            }
        ],
        "bindings": {"example.input.custom": {"service": "listener"}},
        "services": {"listener": "galadril_plugins.example.listener.Service"},
    }
    registry = PluginRegistry.from_manifests((manifest,))
    registry.validate_input("example.input.custom")
    assert starts == []
    registry.service("example", "listener")({"tenant": "tenant_a"})
    assert starts == ["tenant_a"]


def test_native_routing_is_not_advertised_as_a_plugin() -> None:
    registry = PluginRegistry.discover()
    assert not any(
        item.id.startswith("routing.") for item in registry.catalog.capabilities
    )
    with pytest.raises(ValueError, match="Unknown plugin service"):
        registry.service("routing", "imap")


def test_service_shutdown_has_a_deadline_and_releases_resources() -> None:
    from galadril_plugin_runtime.worker import run_service

    cleaned: list[bool] = []

    class Service:
        async def run(self, stop: asyncio.Event) -> None:
            try:
                stop.set()
                await asyncio.Event().wait()
            finally:
                cleaned.append(True)

    async def run() -> None:
        with pytest.raises(RuntimeError, match="shutdown"):
            await run_service(Service(), asyncio.Event(), grace_seconds=0.01)

    asyncio.run(run())
    assert cleaned == [True]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
