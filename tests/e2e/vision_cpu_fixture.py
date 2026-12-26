"""One read-only published CPU workload with equivalent Vision limits."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, TypedDict
from uuid import uuid4

from assertions import require_mapping, require_sequence
from pipeline_definition import pipeline_fixture
from pydantic import JsonValue

VISION_CPU_GROUPS = ("galadril-e2e-ingress", "galadril-e2e-gpu")
VISION_CPU_SERVICES = ("vision-cpu-ingress", "vision-cpu-worker")
VISION_DURABLE_CPU_GROUPS = (*VISION_CPU_GROUPS, "galadril-e2e-cpu")
VISION_CAUSAL_GROUP = "galadril-e2e-causal"
VISION_CAUSAL_SERVICE = "vision-cpu-causal-worker"
_CPU_COMMAND_SERVICE = "vision-cpu-command-worker"
_CPU_GIB = 1 << 30
_CPU_LIMIT = 3
_MEMORY_LIMIT = "4g"
_MODEL_ENV: dict[str, JsonValue] = {
    "GALADRIL_DEVICE": "cpu",
    "GALADRIL_E2E_VISION_SIGLIP": "1",
    "GALADRIL_ONNX_INTRA_OP_THREADS": "1",
    "GALADRIL_ONNX_INTER_OP_THREADS": "1",
    "HF_HUB_OFFLINE": "1",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "TOKENIZERS_PARALLELISM": "false",
}
_REGISTRY = "http://127.0.0.1:50054"
_GATEWAY = "http://127.0.0.1:8082"
_KEY_FILE = "/run/gol-worker-secrets/worker-key"


class VisionCpuMode(StrEnum):
    """The Rust execution modes for the same CPU workload."""

    LOCAL = "rust-local"
    RAY = "rust-ray-managed"


@dataclass(frozen=True, slots=True)
class CpuStepProfile:
    """An exact fixture step and its operator-provisioned worker profile."""

    step: str
    profile: str
    lane: Literal["cpu", "gpu", "causal"]


_INFERENCE_PROFILE = CpuStepProfile("infer", "cpu-inference", "gpu")
_DURABLE_PROFILES = (
    _INFERENCE_PROFILE,
    CpuStepProfile("resolve", "cpu-resolve", "cpu"),
    CpuStepProfile("sink", "cpu-sink", "cpu"),
)


class CpuPipeline(TypedDict):
    """The source and terminal inference step used by CPU qualification."""

    version: int
    name: str
    sources: list[dict[str, object]]
    pipeline: list[dict[str, object]]


def cpu_pipeline_fixture(tenant: str, pipeline: str) -> CpuPipeline:
    """Reuse the lifecycle source and inference model in a read-only route."""
    definition = pipeline_fixture(tenant, pipeline)
    sources = (
        require_mapping(source, "source")
        for source in require_sequence(definition["sources"], "sources")
    )
    steps = (
        require_mapping(step, "step")
        for step in require_sequence(definition["pipeline"], "steps")
    )
    return {
        "version": 1,
        "name": pipeline,
        "sources": [
            source for source in sources if source.get("id") == "e2e_text"
        ],
        "pipeline": [step for step in steps if step.get("step") == "infer"],
    }


@dataclass(frozen=True, slots=True)
class NativeCpuFiles:
    """Files installed on the fixture's isolated application volume."""

    ingress: dict[str, JsonValue]
    worker: dict[str, JsonValue]
    profiles: dict[str, JsonValue]
    command_worker: dict[str, JsonValue] | None = None
    causal_worker: dict[str, JsonValue] | None = None


@dataclass(frozen=True, slots=True)
class RayJournalFixture:
    """Credentials for the controller-only database in the disposable stack."""

    password: str = field(default_factory=lambda: uuid4().hex, repr=False)
    database: str = "vision_cpu_ray_journal"
    owner: str = "vision_cpu_ray_owner"

    @property
    def controller_url(self) -> str:
        """Return the journal connection URI on the Compose network."""
        return f"postgresql://{self.owner}:{self.password}@postgres:5432/{self.database}"


@dataclass(frozen=True, slots=True)
class VisionCpuConfiguration:
    """Selects only the execution mode and its exact immutable binding."""

    compose: dict[str, dict[str, dict[str, JsonValue]]]
    native: NativeCpuFiles
    ray_journal: RayJournalFixture | None
    execution_slots: Literal[1, 2] = 1
    cpu_command_topic: bool = False
    causal_command_topic: bool = False

    @property
    def services(self) -> tuple[str, ...]:
        """Return every Vision process tree included in the Docker setup."""
        return tuple(self.compose["services"])

    def limits(self, service: str) -> tuple[int, int]:
        """Return the Compose declaration as CPU cores and memory bytes."""
        limits = self.compose["services"][service]
        cpus = limits["cpus"]
        memory = limits["mem_limit"]
        if (
            type(cpus) is not int
            or not isinstance(memory, str)
            or not memory.endswith("g")
        ):
            raise ValueError("Invalid CPU benchmark container limits")
        return cpus, int(memory[:-1]) * _CPU_GIB

    @property
    def command_partitions(self) -> Literal[1, 2]:
        """Use one independent command partition per execution slot."""
        return self.execution_slots


def _gateway_endpoints() -> dict[str, JsonValue]:
    return {
        "registry_endpoint": _REGISTRY,
        "gateway_origin": _GATEWAY,
        "gateway_key_file": _KEY_FILE,
        "brokers": "redpanda:9092",
    }


def vision_streaming_ingress_configuration(tenant: str) -> dict[str, JsonValue]:
    """Configure Rust ingress before any pipeline revision is published."""
    return {
        **_gateway_endpoints(),
        "role": "ingress",
        "attest_native_inputs": True,
        "consumer_group": VISION_CPU_GROUPS[0],
        "tenants": [tenant],
        "schema_registry": "http://redpanda:8081",
        "schema_directory": "/schemas/avro",
        "schema_capacity": 16,
    }


def _native_cpu_files(
    mode: VisionCpuMode,
    tenant: str,
    pipeline: str,
    revision: str,
    execution_slots: Literal[1, 2],
    profiles: tuple[CpuStepProfile, ...],
    *,
    durable_workload: bool,
    cpu_dispatch: Literal[1, 2],
) -> NativeCpuFiles:
    resources: dict[str, JsonValue] = {
        "cpu_millis": 1000,
        "memory_bytes": 1 << 30,
        "gpu_millis": 0,
        "vram_bytes": 0,
    }
    child_env: dict[str, JsonValue] = {
        "PATH": "/usr/bin:/bin",
        "GOL_GATEWAY_ENDPOINT": _GATEWAY,
        "GOL_WORKER_KEY_PATH": _KEY_FILE,
        "GRPC_DNS_RESOLVER": "native",
        "PYTHONUNBUFFERED": "1",
        "CUDA_VISIBLE_DEVICES": "",
        "RAY_USAGE_STATS_ENABLED": "0",
        "RAY_ENABLE_UV_RUN_RUNTIME_ENV": "0",
    }
    if durable_workload:
        child_env.update(_MODEL_ENV)
    if mode is VisionCpuMode.RAY:
        child_env.update(
            RAY_AUTH_MODE="token",
            RAY_AUTH_TOKEN=uuid4().hex,
            RAY_enable_agent_fate_share="0",
            RAY_memory_usage_threshold="0.99",
            RAY_raylet_start_wait_time_s="60",
        )

    runtime: dict[str, JsonValue] = {
        "mode": mode.value.removeprefix("rust-"),
        "program": "/app",
        "args": [
            "--profiles",
            "/e2e/vision-cpu-profiles.json",
            "--connectors",
            "/e2e/connectors.yaml",
        ],
        "environment": child_env,
        "idle_seconds": 300,
        "lifecycle_seconds": 60,
        "execution_seconds": 60,
    }

    def worker(
        lane: Literal["gpu", "cpu", "causal"],
        group: str,
        journal_scope: str,
        concurrency: int,
        resident_slots: int,
    ) -> dict[str, JsonValue]:
        capacity = dict(
            resources,
            cpu_millis=1000 * resident_slots,
            memory_bytes=_CPU_GIB * resident_slots,
        )
        lane_runtime = dict(
            runtime,
            capacity=capacity,
            tenant_capacity=capacity,
            worker_limit=resident_slots,
            queue_capacity=concurrency,
        )
        if mode is VisionCpuMode.RAY:
            lane_runtime["journal_scope"] = journal_scope

        return {
            **_gateway_endpoints(),
            "role": "worker",
            "consumer_group": group,
            "lane": lane,
            "database_connections": 2,
            "command_concurrency": concurrency,
            "lease_seconds": 120,
            "renew_seconds": 30,
            "publications": [
                {
                    "tenant": tenant,
                    "pipeline": pipeline,
                    "revision": revision,
                    "step": binding.step,
                    "profile": binding.profile,
                    "resources": resources,
                }
                for binding in profiles
                if binding.lane == lane
            ],
            "runtime": lane_runtime,
        }

    lanes = {binding.lane for binding in profiles}
    return NativeCpuFiles(
        ingress=vision_streaming_ingress_configuration(tenant),
        worker=worker(
            "gpu",
            VISION_CPU_GROUPS[1],
            "e2e-vision-cpu-ray",
            execution_slots,
            execution_slots,
        ),
        profiles={
            binding.profile: {
                "tenant_id": tenant,
                "pipeline_id": pipeline,
                "revision_id": revision,
                "step_id": binding.step,
            }
            for binding in profiles
        },
        # Dispatch can overlap admissions without increasing resident capacity.
        command_worker=worker(
            "cpu",
            VISION_DURABLE_CPU_GROUPS[2],
            "e2e-vision-durable-cpu-ray",
            cpu_dispatch,
            2,
        )
        if "cpu" in lanes
        else None,
        causal_worker=worker(
            "causal",
            VISION_CAUSAL_GROUP,
            "e2e-vision-causal-ray",
            1,
            1,
        )
        if "causal" in lanes
        else None,
    )


def vision_cpu_configuration(
    mode: VisionCpuMode,
    tenant: str,
    pipeline: str,
    revision: str,
    *,
    execution_slots: Literal[1, 2] = 1,
    durable_workload: bool = False,
    cpu_dispatch: Literal[1, 2] = 1,
    compiled_profiles: tuple[CpuStepProfile, ...] | None = None,
) -> VisionCpuConfiguration:
    """Provision matched CPU limits and one dedicated lane per command class."""
    if re.fullmatch(r"[A-Za-z0-9_-]{20,128}", revision) is None:
        raise ValueError("CPU qualification requires an immutable publication")
    if durable_workload and (execution_slots != 1 or cpu_dispatch != 1):
        raise ValueError("Durable parity requires one matched execution slot")

    profiles = compiled_profiles
    if profiles is None:
        profiles = (
            _DURABLE_PROFILES if durable_workload else (_INFERENCE_PROFILE,)
        )
    if len({item.profile for item in profiles}) != len(profiles) or len(
        {item.step for item in profiles}
    ) != len(profiles):
        raise ValueError("Duplicate compiled fixture step or profile")
    if not any(item.lane == "gpu" for item in profiles):
        raise ValueError("CPU qualification requires an inference publication")

    native = _native_cpu_files(
        mode,
        tenant,
        pipeline,
        revision,
        execution_slots,
        profiles,
        durable_workload=durable_workload,
        cpu_dispatch=cpu_dispatch,
    )
    ingress_service, worker_service = VISION_CPU_SERVICES
    roles: dict[str, Literal["ingress", "gpu", "cpu", "causal"]] = {
        ingress_service: "ingress",
        worker_service: "gpu",
    }
    if native.command_worker is not None:
        roles[_CPU_COMMAND_SERVICE] = "cpu"
    if native.causal_worker is not None:
        roles[VISION_CAUSAL_SERVICE] = "causal"

    services: dict[str, dict[str, JsonValue]] = {}
    for service, role in roles.items():
        environment: dict[str, JsonValue] = {"CUDA_VISIBLE_DEVICES": ""}
        if durable_workload:
            environment.update(_MODEL_ENV)
        common: dict[str, JsonValue] = {
            "cpus": _CPU_LIMIT,
            "mem_limit": _MEMORY_LIMIT,
            "restart": "no",
            "environment": environment,
        }
        image_profile = (
            "ingress"
            if role == "ingress"
            else "local-fixture"
            if mode is VisionCpuMode.LOCAL
            else "ray-cpu-fixture"
        )
        common.update(
            image=f"local/galadril-vision-native-{image_profile}:e2e",
            entrypoint=["/usr/local/bin/worker"],
            command=[f"/e2e/{service}.json"],
        )
        if role != "ingress":
            if mode is VisionCpuMode.RAY:
                common["shm_size"] = "6gb"
            environment["VISION_DATABASE_URL"] = (
                "postgresql://galadril_app:galadril_app@postgres:5432/galadril_dev"
            )
        services[service] = common

    return VisionCpuConfiguration(
        {"services": services},
        native,
        RayJournalFixture() if mode is VisionCpuMode.RAY else None,
        execution_slots,
        cpu_command_topic=native.command_worker is not None,
        causal_command_topic=native.causal_worker is not None,
    )
