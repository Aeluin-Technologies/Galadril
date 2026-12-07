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
    """The reference and candidate execution modes for the same workload."""

    PYTHON = "python"
    LOCAL = "rust-local"
    RAY = "rust-ray-managed"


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
    native: NativeCpuFiles | None
    ray_journal: RayJournalFixture | None
    execution_slots: Literal[1, 2] = 1
    cpu_command_topic: bool = False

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


def _native_cpu_files(
    mode: VisionCpuMode,
    tenant: str,
    pipeline: str,
    revision: str,
    execution_slots: Literal[1, 2],
    *,
    durable_workload: bool,
) -> NativeCpuFiles:
    endpoint: dict[str, JsonValue] = {
        "registry_endpoint": _REGISTRY,
        "gateway_origin": _GATEWAY,
        "gateway_key_file": _KEY_FILE,
        "brokers": "redpanda:9092",
    }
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
    else:
        child_env["PYTHONPATH"] = "/e2e/site-packages"
    if mode is VisionCpuMode.RAY:
        child_env.update(
            RAY_AUTH_MODE="token",
            RAY_AUTH_TOKEN=uuid4().hex,
            RAY_enable_agent_fate_share="0",
            RAY_memory_usage_threshold="0.99",
            RAY_raylet_start_wait_time_s="60",
        )

    ingress: dict[str, JsonValue] = {
        "role": "ingress",
        "consumer_group": VISION_CPU_GROUPS[0],
        "tenants": [tenant],
        "schema_registry": "http://redpanda:8081",
        "schema_directory": "/schemas/avro",
        "schema_capacity": 16,
    }
    capacity = dict(
        resources,
        cpu_millis=1000 * execution_slots,
        memory_bytes=(1 << 30) * execution_slots,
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
        "capacity": capacity,
        "tenant_capacity": capacity,
        "worker_limit": execution_slots,
        "queue_capacity": execution_slots,
        "idle_seconds": 300,
        "lifecycle_seconds": 60,
        "execution_seconds": 60,
    }
    if mode is VisionCpuMode.RAY:
        runtime["journal_scope"] = "e2e-vision-cpu-ray"

    def publication(step: str, profile: str) -> dict[str, JsonValue]:
        return {
            "tenant": tenant,
            "pipeline": pipeline,
            "revision": revision,
            "step": step,
            "profile": profile,
            "resources": resources,
        }

    worker: dict[str, JsonValue] = {
        "role": "worker",
        "consumer_group": VISION_CPU_GROUPS[1],
        "lane": "gpu",
        "database_connections": 2,
        "command_concurrency": execution_slots,
        "lease_seconds": 120,
        "renew_seconds": 30,
        "publications": [publication("infer", "cpu-inference")],
        "runtime": runtime,
    }
    steps = {"cpu-inference": "infer"}
    command_worker: dict[str, JsonValue] | None = None
    if durable_workload:
        steps.update({"cpu-resolve": "resolve", "cpu-sink": "sink"})
        # Resolve and sink have distinct capabilities and can both stay warm.
        # The Kafka lane still owns a single serial command execution.
        command_capacity = dict(
            resources, cpu_millis=2000, memory_bytes=2 * _CPU_GIB
        )
        command_runtime = dict(
            runtime,
            capacity=command_capacity,
            tenant_capacity=command_capacity,
            worker_limit=2,
            queue_capacity=1,
        )
        if mode is VisionCpuMode.RAY:
            command_runtime["journal_scope"] = "e2e-vision-durable-cpu-ray"
        command_overrides: dict[str, JsonValue] = {
            "consumer_group": VISION_DURABLE_CPU_GROUPS[2],
            "lane": "cpu",
            "command_concurrency": 1,
            "publications": [
                publication("resolve", "cpu-resolve"),
                publication("sink", "cpu-sink"),
            ],
            "runtime": command_runtime,
        }
        command_worker = endpoint | worker | command_overrides

    return NativeCpuFiles(
        ingress=endpoint | ingress,
        worker=endpoint | worker,
        profiles={
            profile: {
                "tenant_id": tenant,
                "pipeline_id": pipeline,
                "revision_id": revision,
                "step_id": step,
            }
            for profile, step in steps.items()
        },
        command_worker=command_worker,
    )


def vision_cpu_configuration(
    mode: VisionCpuMode,
    tenant: str,
    pipeline: str,
    revision: str,
    *,
    execution_slots: Literal[1, 2] = 1,
    durable_workload: bool = False,
) -> VisionCpuConfiguration:
    """Provision matched CPU limits and one dedicated lane per command class."""
    if re.fullmatch(r"[A-Za-z0-9_-]{20,128}", revision) is None:
        raise ValueError("CPU qualification requires an immutable publication")
    if mode is VisionCpuMode.PYTHON and execution_slots != 1:
        raise ValueError("The legacy CPU fixture requires one execution slot")

    if durable_workload and execution_slots != 1:
        raise ValueError("Durable parity requires one matched execution slot")

    roles: dict[str, str] = dict(
        zip(VISION_CPU_SERVICES, ("ingress", "gpu"), strict=True)
    )
    if durable_workload:
        roles[_CPU_COMMAND_SERVICE] = "cpu"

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
        if mode is VisionCpuMode.PYTHON:
            if durable_workload and role != "ingress":
                # Both Ray heads share the proxy network namespace.
                environment["RAY_METRICS_EXPORT_PORT"] = ""
            common["command"] = [
                "--bootstrap-config",
                "/e2e/connectors.yaml",
                "--role",
                role,
                "--revision-id",
                revision,
            ]
        else:
            profile = (
                "ingress"
                if role == "ingress"
                else "local"
                if mode is VisionCpuMode.LOCAL
                else "ray-cpu"
            )
            if durable_workload and role != "ingress":
                profile += "-fixture"
            common.update(
                image=f"local/galadril-vision-native-{profile}:e2e",
                entrypoint=["/usr/local/bin/worker"],
                command=[f"/e2e/{service}.json"],
            )
            if role != "ingress":
                environment["VISION_DATABASE_URL"] = (
                    "postgresql://galadril_app:galadril_app@postgres:5432/galadril_dev"
                )
        services[service] = common

    native = (
        None
        if mode is VisionCpuMode.PYTHON
        else _native_cpu_files(
            mode,
            tenant,
            pipeline,
            revision,
            execution_slots,
            durable_workload=durable_workload,
        )
    )
    return VisionCpuConfiguration(
        {"services": services},
        native,
        RayJournalFixture() if mode is VisionCpuMode.RAY else None,
        execution_slots,
        cpu_command_topic=durable_workload,
    )
