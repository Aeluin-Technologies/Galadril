"""Admitted inline text fixtures shared by the Vision Scribe clients."""

from uuid import uuid4

from galadril_ontology import AuthorizedSymbol, GolLease, GolSymbolKind
from galadril_pipeline.config import StepType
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
