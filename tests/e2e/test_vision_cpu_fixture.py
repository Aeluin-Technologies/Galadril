"""CPU qualification keeps workload and container limits fixed across engines."""

import sys

import pytest
from assertions import require_mapping, require_sequence
from vision_cpu_fixture import (
    VISION_CAUSAL_GROUP,
    VISION_CAUSAL_SERVICE,
    CpuStepProfile,
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
    vision_streaming_ingress_configuration,
)


def test_cpu_pipeline_uses_the_lifecycle_inference_model() -> None:
    pipeline = cpu_pipeline_fixture("tenant", "pipeline")
    assert [source["id"] for source in pipeline["sources"]] == ["e2e_text"]
    assert [step["step"] for step in pipeline["pipeline"]] == ["infer"]
    assert pipeline["pipeline"][0]["model"] == "e2e_deterministic"


def test_cpu_qualification_keeps_only_the_two_native_modes() -> None:
    assert tuple(VisionCpuMode) == ("rust-local", "rust-ray-managed")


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
        services = config.compose["services"]
        assert "shm_size" not in services["vision-cpu-ingress"]
        service = services["vision-cpu-worker"]
        expected_image = (
            "ray-cpu-fixture" if mode is VisionCpuMode.RAY else "local-fixture"
        )
        assert (
            service["image"]
            == f"local/galadril-vision-native-{expected_image}:e2e"
        )
        if mode is VisionCpuMode.RAY:
            assert service["shm_size"] == "6gb"
        else:
            assert "shm_size" not in service
        worker = config.native.worker
        [publication] = require_sequence(worker["publications"], "publications")
        assert (
            require_mapping(publication, "publication")["revision"] == revision
        )
        runtime = require_mapping(worker["runtime"], "runtime")
        child = require_mapping(runtime["environment"], "child environment")
        assert "VISION_RAY_JOURNAL_DATABASE_URL" not in child
        assert "PYTHONPATH" not in child
        assert "GALADRIL_E2E_VISION_SIGLIP" not in child
        assert child["GRPC_DNS_RESOLVER"] == "native"
        if mode is VisionCpuMode.RAY:
            assert child["RAY_enable_agent_fate_share"] == "0"
            assert child["RAY_memory_usage_threshold"] == "0.99"
            assert child["RAY_raylet_start_wait_time_s"] == "60"
        assert ("journal_scope" in runtime) is (mode is VisionCpuMode.RAY)
        assert (
            require_mapping(runtime["capacity"], "capacity")["gpu_millis"] == 0
        )
        assert runtime["mode"] == mode.value.removeprefix("rust-")


@pytest.mark.parametrize("mode", tuple(VisionCpuMode))
def test_native_cpu_load_has_two_equal_execution_slots(
    mode: VisionCpuMode,
) -> None:
    configuration = vision_cpu_configuration(
        mode, "tenant", "pipeline", "a" * 32, execution_slots=2
    )
    assert configuration.execution_slots == 2
    assert configuration.command_partitions == 2
    worker = configuration.native.worker
    assert worker["command_concurrency"] == 2
    runtime = require_mapping(worker["runtime"], "runtime")
    assert runtime["worker_limit"] == runtime["queue_capacity"] == 2
    capacity = require_mapping(runtime["capacity"], "total resource budget")
    assert capacity == runtime["tenant_capacity"]
    assert capacity["cpu_millis"] == 2000
    assert capacity["memory_bytes"] == 2 << 30
    assert configuration.compose["services"]["vision-cpu-worker"]["cpus"] == 3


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
            assert environment["GALADRIL_E2E_VISION_SIGLIP"] == "1"
        if mode is VisionCpuMode.RAY:
            assert runtime["journal_scope"] != gpu_runtime["journal_scope"]


@pytest.mark.parametrize("mode", tuple(VisionCpuMode))
def test_compiled_cpu_profiles_pin_each_lane_without_enabling_siglip(
    mode: VisionCpuMode,
) -> None:
    profiles = (
        CpuStepProfile("infer", "core-infer", "gpu"),
        CpuStepProfile("resolve", "core-resolve", "cpu"),
        CpuStepProfile("sink", "core-sink", "cpu"),
        CpuStepProfile("causal", "core-causal", "causal"),
        CpuStepProfile("empirical_infer", "empirical-infer", "gpu"),
        CpuStepProfile("empirical_resolve", "empirical-resolve", "cpu"),
        CpuStepProfile("empirical_sink", "empirical-sink", "cpu"),
    )
    revision = "d" * 32
    configuration = vision_cpu_configuration(
        mode, "tenant", "pipeline", revision, compiled_profiles=profiles
    )
    assert (
        configuration.cpu_command_topic and configuration.causal_command_topic
    )
    assert (
        configuration.native.ingress
        == vision_streaming_ingress_configuration("tenant")
    )
    assert configuration.native.ingress["tenants"] == ["tenant"]
    assert "publications" not in configuration.native.ingress
    assert VISION_CAUSAL_SERVICE in configuration.services
    image_profile = (
        "local-fixture" if mode is VisionCpuMode.LOCAL else "ray-cpu-fixture"
    )
    services = configuration.compose["services"]
    assert (
        services["vision-cpu-ingress"]["image"]
        == "local/galadril-vision-native-ingress:e2e"
    )
    assert all(
        services[service]["image"]
        == f"local/galadril-vision-native-{image_profile}:e2e"
        for service in configuration.services
        if service != "vision-cpu-ingress"
    )
    command = configuration.native.command_worker
    causal = configuration.native.causal_worker
    assert command is not None and causal is not None
    assert causal["consumer_group"] == VISION_CAUSAL_GROUP
    journals: set[object] = set()
    for lane, worker in (
        ("gpu", configuration.native.worker),
        ("cpu", command),
        ("causal", causal),
    ):
        assert worker["lane"] == lane
        publications = [
            require_mapping(item, "stable publication")
            for item in require_sequence(worker["publications"], "publications")
        ]
        for binding, publication in zip(
            (item for item in profiles if item.lane == lane),
            publications,
            strict=True,
        ):
            assert publication["step"] == binding.step
            assert publication["profile"] == binding.profile
            assert publication["revision"] == revision
            assert configuration.native.profiles[binding.profile] == {
                "tenant_id": "tenant",
                "pipeline_id": "pipeline",
                "revision_id": revision,
                "step_id": binding.step,
            }
        runtime = require_mapping(worker["runtime"], "worker runtime")
        environment = require_mapping(
            runtime["environment"], "child environment"
        )
        assert "GALADRIL_E2E_VISION_SIGLIP" not in environment
        assert "PYTHONPATH" not in environment
        if mode is VisionCpuMode.RAY:
            journals.add(runtime["journal_scope"])
        else:
            assert "journal_scope" not in runtime
    assert len(journals) == (3 if mode is VisionCpuMode.RAY else 0)


def test_exact_cpu_profile_mapping_rejects_duplicate_bindings() -> None:
    binding = CpuStepProfile("infer", "inference", "gpu")
    with pytest.raises(ValueError, match="Duplicate compiled fixture"):
        vision_cpu_configuration(
            VisionCpuMode.LOCAL,
            "tenant",
            "pipeline",
            "a" * 32,
            compiled_profiles=(binding, binding),
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
