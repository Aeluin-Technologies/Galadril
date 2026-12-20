"""Admitted inline text fixtures shared by the Vision Scribe clients."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
from galadril_model_client import ModelClient
from galadril_ontology import AuthorizedSymbol, GolLease, GolSymbolKind
from galadril_pipeline.config import StepType
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_vision.common.config import VisionConfig


def scribe_config() -> VisionConfig:
    """Provision a synthetic tenant with an isolated Scribe endpoint."""
    return VisionConfig.model_validate(
        {
            "name": "mail",
            "runtime_revision_id": "a" * 32,
            "connectors": {
                "kafka": {
                    "brokers": ["kafka:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-test",
                },
                "s3": {
                    "endpoint": "http://storage:9000",
                    "access_key": "test",
                    "secret_key": "test",
                    "region": "us-east-1",
                    "bucket": "raw",
                },
                "postgres": {
                    "database": "test",
                    "host": "postgres:5432",
                    "user": "test",
                    "password": "test",
                },
                "spicedb": {"endpoint": "spicedb:50051", "token": "test"},
                "scribe_endpoint": "http://scribe:8090",
            },
        }
    )


def scribe_command(
    content: str = "Hello", *, timestamp: str = "2026-10-26T00:00:00Z"
) -> PipelineCommand:
    """Issue a single text record carrying metadata excluded from indexing."""
    return PipelineCommand(
        correlation_id=uuid4(),
        pipeline="mail",
        tenant_id="tenant_a",
        step="memory",
        step_type=StepType.SINK,
        resource_class=ResourceClass.CPU,
        payload={
            "record": {
                "record_id": "record",
                "timestamp": timestamp,
                "raw_payload": {
                    "content": content,
                    "metadata": {
                        "evidence_v1": {
                            "originator": "alice@example.org",
                            "title": "Meeting",
                        },
                    },
                },
            }
        },
    )


def scribe_lease(tenant_id: str = "tenant_a") -> GolLease:
    """Allow just one selector for the requested tenant."""
    return GolLease(
        tenantId=tenant_id,
        ontologyId="communication.mail",
        ontologyVersion="1.0.0",
        sourceRevision="s",
        generationId="g",
        contextId="server-context",
        symbols=(
            AuthorizedSymbol(
                key="communication.mail::Message",
                name="Message",
                kind=GolSymbolKind.ENTITY,
                version="1.0.0",
            ),
        ),
    )


def local_plan(profile: EmbeddingProfile, tenant: str) -> dict[str, object]:
    """Describe distinct pinned roles while preserving one admission."""
    ticket = str(uuid4())

    def route(encoder: Encoder, name: str) -> dict[str, object]:
        return {
            "execution": {
                "tenant": tenant,
                "slot": "entity.embedding",
                "capability": "embedding",
                "model": encoder.model,
                "adapter": "qwen3",
                "deployment": name,
                "revision": encoder.revision,
                "profile_revision": "a" * 32,
                "provider": "ray",
                "remote_weights_unverified": False,
                "execution_id": ticket,
                "origin": "platform",
                "contract_sha256": encoder.execution_id,
            },
            "target": {
                "kind": "ray",
                "runtime": "qwen3",
                "cpus": 1,
                "gpus": 0,
                "artifact": {
                    "version": "v1",
                    "license": "test",
                    "weights": encoder.artifact_sha256,
                    "tokenizer": "a" * 64,
                    "preprocessing": "b" * 64,
                },
            },
            "definition": {
                "id": name,
                "model": encoder.model,
                "capabilities": ["embedding"],
                "modalities": list(encoder.modalities),
                "input_schema": "text",
                "output_schema": "vector",
                "max_batch": 1,
                "context": 4096,
                "streaming": False,
                "partition": "none",
                "composition": "single",
            },
        }

    return {
        **route(profile.index, "index"),
        "query": route(profile.query, "query"),
        "embedding_profile": profile.model_dump(mode="json"),
    }


@contextmanager
def broker(
    respond: Callable[[httpx.Request], httpx.Response],
) -> Generator[None]:
    """Run the actual model client on a synthetic, credential-free transport."""
    with TemporaryDirectory() as root:
        key = Path(root) / "key"
        key.write_bytes(b"a" * 32)
        client = ModelClient(
            "http://gateway", key, httpx.MockTransport(respond)
        )
        with patch.object(ModelClient, "configured", return_value=client):
            yield
