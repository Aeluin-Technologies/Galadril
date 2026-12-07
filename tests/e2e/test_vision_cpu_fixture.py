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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
