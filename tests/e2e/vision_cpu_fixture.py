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
        "PYTHONPATH": "/e2e/site-packages",
        "PYTHONUNBUFFERED": "1",
        "CUDA_VISIBLE_DEVICES": "",
        "RAY_USAGE_STATS_ENABLED": "0",
        "RAY_ENABLE_UV_RUN_RUNTIME_ENV": "0",
    }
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

    worker: dict[str, JsonValue] = {
        "role": "worker",
        "consumer_group": VISION_CPU_GROUPS[1],
        "lane": "gpu",
        "database_connections": 2,
        "command_concurrency": execution_slots,
        "lease_seconds": 120,
        "renew_seconds": 30,
        "publications": [
            {
                "tenant": tenant,
                "pipeline": pipeline,
                "revision": revision,
                "step": "infer",
                "profile": "cpu-inference",
                "resources": resources,
            }
        ],
        "runtime": runtime,
    }
    return NativeCpuFiles(
        ingress=endpoint | ingress,
        worker=endpoint | worker,
        profiles={
            "cpu-inference": {
                "tenant_id": tenant,
                "pipeline_id": pipeline,
                "revision_id": revision,
                "step_id": "infer",
            }
        },
    )


def vision_cpu_configuration(
    mode: VisionCpuMode,
    tenant: str,
    pipeline: str,
    revision: str,
    *,
    execution_slots: Literal[1, 2] = 1,
) -> VisionCpuConfiguration:
    """Use one producer and one worker with identical limits in all modes."""
    if re.fullmatch(r"[A-Za-z0-9_-]{20,128}", revision) is None:
        raise ValueError("CPU qualification requires an immutable publication")
    if mode is VisionCpuMode.PYTHON and execution_slots != 1:
        raise ValueError("The legacy CPU fixture requires one execution slot")

    services: dict[str, dict[str, JsonValue]] = {}
    for service, role in zip(
        VISION_CPU_SERVICES, ("ingress", "gpu"), strict=True
    ):
        common: dict[str, JsonValue] = {
            "cpus": 3,
            "mem_limit": "4g",
            "restart": "no",
            "environment": {"CUDA_VISIBLE_DEVICES": ""},
        }
        if mode is VisionCpuMode.PYTHON:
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
            common.update(
                image=f"local/galadril-vision-native-{profile}:e2e",
                entrypoint=["/usr/local/bin/worker"],
                command=[f"/e2e/{service}.json"],
            )
            if role == "gpu":
                common["environment"] = {
                    "CUDA_VISIBLE_DEVICES": "",
                    "VISION_DATABASE_URL": "postgresql://galadril_app:galadril_app@postgres:5432/galadril_dev",
                }
        services[service] = common

    native = (
        None
        if mode is VisionCpuMode.PYTHON
        else _native_cpu_files(
            mode, tenant, pipeline, revision, execution_slots
        )
    )
    return VisionCpuConfiguration(
        {"services": services},
        native,
        RayJournalFixture() if mode is VisionCpuMode.RAY else None,
        execution_slots,
    )
