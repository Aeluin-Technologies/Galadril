"""Contract tests for the shipped scientific worker launchers."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from io import BytesIO, TextIOWrapper
from pathlib import Path
from typing import Never

import pytest
from galadril_execution_adapter import ray_backend
from galadril_execution_adapter.ray_backend import RaySettings
from galadril_execution_adapter.wire import Response, StatusResult
from galadril_execution_adapter.worker import WorkerFactory
from galadril_scientific_worker import launcher, local_cli
from galadril_scientific_worker.__main__ import main as ray_main
from galadril_scientific_worker.profiles import WorkerProfile


@pytest.fixture
def launch_arguments(tmp_path: Path) -> list[str]:
    """Provision one approved profile without loading a scientific model."""
    profiles = tmp_path / "profiles.json"
    profiles.write_text(
        json.dumps(
            {
                "test-profile": {
                    "tenant_id": "test-tenant",
                    "pipeline_id": "test-pipeline",
                    "revision_id": "test-pipeline-revision",
                    "step_id": "test-step",
                }
            }
        ),
        encoding="utf-8",
    )
    return [
        "--profiles",
        str(profiles),
        "--connectors",
        str(tmp_path / "connectors"),
    ]


@pytest.mark.parametrize("run", [local_cli.main, ray_main])
def test_local_cli_serves_a_stdio_frame_and_returns_at_eof(
    run: Callable[[Sequence[str]], int],
    launch_arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capfdbinary: pytest.CaptureFixture[bytes],
) -> None:
    """Exercise Local protocol I/O through both public command entry points."""
    monkeypatch.setenv("GALADRIL_DEVICE", "cuda")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")

    with TextIOWrapper(
        BytesIO(
            b'{"version":1,"id":23,"operation":{"type":"status","worker":"generation-1"}}\n'
        )
    ) as source:
        monkeypatch.setattr(sys, "stdin", source)
        assert run(["--mode", "local", *launch_arguments]) == 0

    captured = capfdbinary.readouterr()
    assert captured.err == b""
    response = Response.model_validate_json(captured.out)
    assert response.id == 23
    assert response.outcome == StatusResult(state="unknown")
    assert os.environ["GALADRIL_DEVICE"] == "cpu"
    assert os.environ["CUDA_VISIBLE_DEVICES"] == ""


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        (["--mode", "managed"], "invalid choice"),
        (["--mode", "distributed"], "invalid choice"),
        (
            ["--address", "ray://cluster.example:10001"],
            "unrecognized arguments",
        ),
    ],
)
def test_local_only_cli_rejects_ray_arguments(
    arguments: list[str],
    reason: str,
    launch_arguments: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep Ray deployment options out of the Local-only executable."""
    with pytest.raises(SystemExit) as failure:
        local_cli.main([*launch_arguments, *arguments])

    assert failure.value.code == 2
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize(
    "arguments",
    [
        ["--mode", "local", "--address", "ray://cluster.example:10001"],
        ["--mode", "managed", "--address", "ray://cluster.example:10001"],
        ["--mode", "distributed"],
        ["--mode", "managed", "--namespace", " "],
    ],
)
def test_ray_cli_rejects_invalid_deployment_settings(
    arguments: list[str],
    launch_arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reject invalid configuration before starting or contacting Ray."""

    def reject_bridge(
        _settings: RaySettings, _factories: Mapping[str, WorkerFactory]
    ) -> None:
        pytest.fail("Invalid configuration reached the bridge")

    monkeypatch.setattr(ray_backend, "run_ray_bridge", reject_bridge)

    assert ray_main([*launch_arguments, *arguments]) == 1
    assert "Scientific adapter exited (ValueError)" in caplog.messages


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["--mode", "managed"], RaySettings(mode="managed")),
        (
            [
                "--mode",
                "distributed",
                "--address",
                "ray://cluster.example:10001",
                "--namespace",
                "vision-test",
                "--call-timeout-seconds",
                "4.5",
                "--max-workers",
                "3",
            ],
            RaySettings(
                mode="distributed",
                address="ray://cluster.example:10001",
                namespace="vision-test",
                call_timeout_seconds=4.5,
                max_workers=3,
            ),
        ),
    ],
)
def test_ray_cli_passes_valid_deployment_settings_to_one_bridge(
    arguments: list[str],
    expected: RaySettings,
    launch_arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forward both Ray deployments through the same validated bridge call."""
    started: list[tuple[RaySettings, tuple[str, ...]]] = []

    def record_bridge(
        settings: RaySettings, factories: Mapping[str, WorkerFactory]
    ) -> None:
        started.append((settings, tuple(factories)))

    monkeypatch.setattr(ray_backend, "run_ray_bridge", record_bridge)

    assert ray_main([*launch_arguments, *arguments]) == 0
    assert started == [(expected, ("test-profile",))]


def test_distributed_factory_keeps_driver_model_policy(
    launch_arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The actor factory must not depend on inheriting the driver's environment."""
    observed: list[frozenset[str]] = []

    def inspect_factory(
        profile: WorkerProfile, connectors: Path, bindings: frozenset[str]
    ) -> Never:
        observed.append(bindings)
        raise RuntimeError("Captured factory")

    monkeypatch.setattr(launcher, "_create_worker", inspect_factory)
    monkeypatch.setenv("GALADRIL_MODEL_RAY_BIND", "127.0.0.1:8409")
    options = launcher.parse_arguments(launch_arguments, modes=("distributed",))
    factories = launcher.provisioned_factories(
        options, bindings=frozenset({"e2e_deterministic"})
    )
    monkeypatch.delenv("GALADRIL_MODEL_RAY_BIND")
    with pytest.raises(RuntimeError, match="Captured factory"):
        factories["test-profile"]()
    assert observed == [frozenset()]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
