"""CPU qualification keeps workload and container limits fixed across engines."""

import sys

import pytest
from assertions import require_mapping, require_sequence
from vision_cpu_fixture import (
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
)


def test_cpu_pipeline_uses_the_lifecycle_inference_model() -> None:
    pipeline = cpu_pipeline_fixture("tenant", "pipeline")
    assert [source["id"] for source in pipeline["sources"]] == ["e2e_text"]
    assert [step["step"] for step in pipeline["pipeline"]] == ["infer"]
    assert pipeline["pipeline"][0]["model"] == "e2e_deterministic"


def test_cpu_modes_keep_equal_limits_and_pin_the_native_worker() -> None:
    revision = "a" * 32
    configurations = {
        mode: vision_cpu_configuration(mode, "tenant", "pipeline", revision)
        for mode in VisionCpuMode
    }
    for mode, config in configurations.items():
        assert (config.ray_journal is not None) is (mode is VisionCpuMode.RAY)
        assert config.compose["services"]["vision-cpu-worker"]["cpus"] == 3
        assert (
            config.compose["services"]["vision-cpu-ingress"]["mem_limit"]
            == "4g"
        )
        if mode is not VisionCpuMode.PYTHON:
            assert config.native is not None
            worker = config.native.worker
            [publication] = require_sequence(
                worker["publications"], "publications"
            )
            assert (
                require_mapping(publication, "publication")["revision"]
                == revision
            )
            runtime = require_mapping(worker["runtime"], "runtime")
            child = require_mapping(runtime["environment"], "child environment")
            assert "VISION_RAY_JOURNAL_DATABASE_URL" not in child
            assert ("journal_scope" in runtime) is (mode is VisionCpuMode.RAY)
            assert (
                require_mapping(runtime["capacity"], "capacity")["gpu_millis"]
                == 0
            )
            assert runtime["mode"] == mode.value.removeprefix("rust-")


@pytest.mark.parametrize("mode", (VisionCpuMode.LOCAL, VisionCpuMode.RAY))
def test_native_cpu_load_has_two_equal_execution_slots(
    mode: VisionCpuMode,
) -> None:
    configuration = vision_cpu_configuration(
        mode, "tenant", "pipeline", "a" * 32, execution_slots=2
    )
    assert configuration.execution_slots == 2
    assert configuration.command_partitions == 2
    assert configuration.native is not None
    worker = configuration.native.worker
    assert worker["command_concurrency"] == 2
    runtime = require_mapping(worker["runtime"], "runtime")
    assert runtime["worker_limit"] == runtime["queue_capacity"] == 2
    capacity = require_mapping(runtime["capacity"], "total resource budget")
    assert capacity == runtime["tenant_capacity"]
    assert capacity["cpu_millis"] == 2000
    assert capacity["memory_bytes"] == 2 << 30
    assert configuration.compose["services"]["vision-cpu-worker"]["cpus"] == 3


def test_legacy_cpu_load_requires_its_existing_single_slot() -> None:
    with pytest.raises(ValueError, match="requires one execution slot"):
        vision_cpu_configuration(
            VisionCpuMode.PYTHON,
            "tenant",
            "pipeline",
            "a" * 32,
            execution_slots=2,
        )


def test_durable_cpu_fixture_uses_three_roles_and_isolates_ray_journals() -> (
    None
):
    for mode in VisionCpuMode:
        settings = vision_cpu_configuration(
            mode, "tenant", "pipeline", "a" * 32, durable_workload=True
        )
        assert settings.cpu_command_topic
        assert settings.services == (
            "vision-cpu-ingress",
            "vision-cpu-worker",
            "vision-cpu-command-worker",
        )
        services = settings.compose["services"]
        assert [settings.limits(service) for service in settings.services] == [
            (3, 4 << 30)
        ] * 3

        if mode is VisionCpuMode.PYTHON:
            for service in ("vision-cpu-worker", "vision-cpu-command-worker"):
                environment = require_mapping(
                    services[service]["environment"],
                    "legacy worker environment",
                )
                assert environment["RAY_METRICS_EXPORT_PORT"] == ""
            assert services["vision-cpu-command-worker"]["command"] == [
                "--bootstrap-config",
                "/e2e/connectors.yaml",
                "--role",
                "cpu",
                "--revision-id",
                "a" * 32,
            ]
            assert settings.native is None
            continue

        assert settings.native is not None
        name = "local" if mode is VisionCpuMode.LOCAL else "ray-cpu"
        assert services["vision-cpu-worker"]["image"] == (
            f"local/galadril-vision-native-{name}-fixture:e2e"
        )
        worker = settings.native.command_worker
        assert worker is not None
        assert worker["lane"] == "cpu"
        assert worker["command_concurrency"] == 1
        publications = require_sequence(
            worker["publications"], "CPU publications"
        )
        assert [
            require_mapping(item, "binding")["step"] for item in publications
        ] == ["resolve", "sink"]
        assert set(settings.native.profiles) == {
            "cpu-inference",
            "cpu-resolve",
            "cpu-sink",
        }
        runtime = require_mapping(worker["runtime"], "command runtime")
        assert runtime["worker_limit"] == 2
        assert runtime["queue_capacity"] == 1
        capacity = require_mapping(
            runtime["capacity"], "distinct resident profiles"
        )
        assert capacity["cpu_millis"] == 2000
        assert capacity["memory_bytes"] == 2 << 30
        gpu_runtime = require_mapping(
            settings.native.worker["runtime"], "inference runtime"
        )
        for bound_runtime in (runtime, gpu_runtime):
            environment = require_mapping(
                bound_runtime["environment"], "child environment"
            )
            assert "PYTHONPATH" not in environment
        if mode is VisionCpuMode.RAY:
            assert runtime["journal_scope"] != gpu_runtime["journal_scope"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
