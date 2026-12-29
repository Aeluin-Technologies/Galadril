"""Service deployment is explicit, declarative, and independent from discovery."""

import sys

import pytest
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.deployment import (
    compose_service,
    service_deployment,
)
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at


def test_oversized_digest_pinned_image_is_rejected() -> None:
    registry = PluginRegistry.from_manifests(
        (
            {
                "id": "fixture",
                "version": "1.0.0",
                "capabilities": [],
                "bindings": {},
                "services": {
                    "listener": "galadril_plugins.fixture.listener.Service"
                },
            },
        )
    )
    with pytest.raises(ValueError, match="image exceeds limit"):
        service_deployment(
            registry,
            "fixture",
            "listener",
            image="registry/" + "a" * 65536 + "@sha256:" + "a" * 64,
            secret="plugin-fixture",
            namespace="galadril",
        )


def test_selected_service_produces_a_scoped_hardened_deployment() -> None:
    registry = PluginRegistry.from_manifests(
        (
            {
                "id": "fixture",
                "version": "1.0.0",
                "capabilities": [],
                "bindings": {},
                "services": {
                    "listener": "galadril_plugins.fixture.listener.Service"
                },
            },
        )
    )
    deployment = service_deployment(
        registry,
        "fixture",
        "listener",
        image="registry/plugins@sha256:" + "a" * 64,
        secret="plugin-fixture",
        namespace="galadril",
    )
    pod = json_at(deployment["spec"], "template", "spec")
    container = json_at(pod, "containers", 0)
    assert json_at(container, "args") == ["fixture", "listener"]
    assert (
        json_at(container, "securityContext", "readOnlyRootFilesystem") is True
    )
    assert json_at(pod, "automountServiceAccountToken") is False
    assert json_at(container, "envFrom") == [
        {"secretRef": {"name": "plugin-fixture"}}
    ]
    assert json_at(pod, "terminationGracePeriodSeconds") == 30
    assert "galadril_plugins.fixture.listener" not in str(deployment)
    compose = compose_service(
        registry,
        "fixture",
        "listener",
        image="registry/plugins@sha256:" + "a" * 64,
        environment_file="./.local/plugin.env",
    )
    services = compose["services"]
    assert isinstance(services, dict)
    assert len(services) == 1
    worker = next(iter(services.values()))
    assert json_at(worker, "profiles") == ["plugins"]
    assert json_at(worker, "command") == ["fixture", "listener"]
    assert json_at(worker, "read_only") is True
    assert json_at(worker, "env_file") == ["./.local/plugin.env"]
    assert json_at(worker, "stop_grace_period") == "30s"
    with pytest.raises(ValueError):
        service_deployment(
            registry,
            "fixture",
            "absent",
            image="image:tag",
            secret="secret",
            namespace="galadril",
        )
    with pytest.raises(ValueError):
        service_deployment(
            registry,
            "fixture",
            "listener",
            image="image:latest",
            secret="../secret",
            namespace="galadril",
        )


def test_deployment_cli_writes_only_machine_readable_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from galadril_plugin_runtime import deployment

    def discover() -> PluginRegistry:
        return PluginRegistry.from_manifests(
            (
                {
                    "id": "fixture",
                    "version": "1.0.0",
                    "capabilities": [],
                    "bindings": {},
                    "services": {
                        "listener": "galadril_plugins.fixture.Listener"
                    },
                },
            )
        )

    monkeypatch.setattr(PluginRegistry, "discover", discover)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "deployment",
            "fixture",
            "listener",
            "--image",
            "registry/plugins@sha256:" + "a" * 64,
            "--secret",
            "plugin-fixture",
        ],
    )
    deployment.main()
    payload = TypeAdapter(JsonValue).validate_json(capsys.readouterr().out)
    assert json_at(payload, "kind") == "Deployment"


def test_native_services_launch_only_the_packaged_binary() -> None:
    registry = PluginRegistry.from_manifests(
        (
            {
                "id": "fixture",
                "version": "1.0.0",
                "capabilities": [],
                "bindings": {},
                "services": {
                    "tracker": {"runtime": "native", "command": ["/tracker"]}
                },
            },
        )
    )
    deployment = service_deployment(
        registry,
        "fixture",
        "tracker",
        image="registry/tracker@sha256:" + "a" * 64,
        secret="capture-key",
        namespace="galadril",
    )
    container = json_at(deployment["spec"], "template", "spec", "containers", 0)
    assert json_at(container, "command") == ["/tracker"]
    assert json_at(container, "args") == []
    compose = compose_service(
        registry,
        "fixture",
        "tracker",
        image="registry/tracker@sha256:" + "a" * 64,
        environment_file="./tracker.env",
    )
    services = compose["services"]
    assert isinstance(services, dict)
    assert len(services) == 1
    worker = next(iter(services.values()))
    assert json_at(worker, "entrypoint") == ["/tracker"]
    assert json_at(worker, "command") == []
    with pytest.raises(ValueError, match="native"):
        registry.service("fixture", "tracker")


def test_disabled_service_cannot_be_rendered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "")
    registry = PluginRegistry.discover()
    image = "registry/plugins@sha256:" + "a" * 64

    with pytest.raises(ValueError, match="Unknown packaged plugin service"):
        service_deployment(
            registry,
            "sensor",
            "listener",
            image=image,
            secret="plugin-fixture",
            namespace="galadril",
        )
    with pytest.raises(ValueError, match="Unknown packaged plugin service"):
        compose_service(
            registry,
            "sensor",
            "listener",
            image=image,
            environment_file="./.local/plugin.env",
        )


@pytest.mark.parametrize("environment_file", ["", "env\nfile", "e" * 4097])
def test_compose_respects_environment_file_boundary(
    monkeypatch: pytest.MonkeyPatch, environment_file: str
) -> None:
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "sensor")
    registry = PluginRegistry.discover()
    assert ("sensor", "listener") in registry.services()

    with pytest.raises(ValueError, match="Invalid deployment environment file"):
        compose_service(
            registry,
            "sensor",
            "listener",
            image="registry/plugins@sha256:" + "a" * 64,
            environment_file=environment_file,
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
