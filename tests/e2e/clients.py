"""Typed clients and probes used by the pipeline lifecycle E2E test."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import ssl
import time
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from threading import Event
from typing import Protocol, TypedDict, cast, runtime_checkable
from urllib.parse import unquote, urlsplit
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import aioboto3
import grpc
import httpx
import psycopg
from assertions import (
    eventually,
    is_json_object,
    iter_json_objects,
    require_mapping,
    require_sequence,
    tempo_error_spans,
)
from authentication import authenticated_token as authenticated_token
from authzed.api.v1 import (
    AsyncClient,
    CheckPermissionRequest,
    CheckPermissionResponse,
    Consistency,
    ObjectReference,
    ReadRelationshipsRequest,
    Relationship,
    RelationshipFilter,
    RelationshipUpdate,
    SubjectReference,
    WriteRelationshipsRequest,
)
from botocore.exceptions import ClientError
from confluent_kafka import (
    Consumer,
    KafkaError,
    KafkaException,
    Producer,
    TopicPartition,
)
from confluent_kafka import (
    Message as KafkaMessage,
)
from confluent_kafka.admin import AdminClient
from galadril_pipeline.config import StepType
from galadril_pipeline.events import (
    EventStatus,
    Failure,
    PipelineCommand,
    ResourceClass,
    StepResult,
)
from galadril_registry_api import registry_pb2
from google.protobuf.message import Message
from psycopg import sql
from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError

from infrastructure.envoy.testing import identity_files

TENANT_ID = "debug_tenant"
UPLOADER_ID = "e2e_uploader"
OUTSIDER_ID = "e2e_outsider"
PIPELINE_ID = "e2e_pipeline"
ONTOLOGY_ID = "e2e.lifecycle"
GATEWAY_URL = "https://127.0.0.1:18080/graphql"
REGISTRY_TARGET = "127.0.0.1:15052"
POSTGRES_DSN = "postgresql://postgres:postgres@127.0.0.1:15432/galadril_dev"
POSTGRES_GRAPH_NAME = "galadril_dev"
SPICEDB_TARGET = "127.0.0.1:15051"
SPICEDB_TOKEN = "secret_key"
VISION_RUNTIME_READY_TIMEOUT_SECONDS = 300.0

_VISION_CONSUMER_GROUPS = (
    "galadril-e2e-ingress",
    "galadril-e2e-cpu",
    "galadril-e2e-gpu",
    "galadril-e2e-causal",
)
_JSON = TypeAdapter(JsonValue, config=ConfigDict(hide_input_in_errors=True))
_CAUSAL_COMMAND_LABEL = "e2e:causal"
_KAFKA_POLL_SECONDS = 0.5


def gateway_tls_context() -> ssl.SSLContext:
    """Verifies the ephemeral public listener certificate without disabling TLS."""
    return ssl.create_default_context(
        cadata=identity_files()["identity/gateway/ca.pem"].decode("ascii")
    )


class _ConsumerGroupFuture(Protocol):
    def result(self, timeout: float | None = None) -> object:
        """Returns one broker description or raises its Kafka error."""


@runtime_checkable
class _ConsumerGroupDescription(Protocol):
    @property
    def members(self) -> object: ...


class _ConsumerGroupAdmin(Protocol):
    def describe_consumer_groups(
        self, group_ids: list[str], *, request_timeout: float
    ) -> Mapping[str, _ConsumerGroupFuture]: ...


@dataclass(frozen=True, slots=True)
class DerivedPipelineState:
    """Durable state proving every Vision step and outbox write completed."""

    entity_id: str
    state_value: Mapping[str, object]
    correlation_id: str
    completed_steps: frozenset[str]


@dataclass(frozen=True, slots=True)
class S3ObjectEvidence:
    """Trusted metadata and tags persisted by Gateway on the final object."""

    metadata: Mapping[str, str] = field(repr=False)
    tags: Mapping[str, str]
    etag: str | None = None


@dataclass(frozen=True, slots=True)
class RelationshipSpec:
    """One exact relationship written to or removed from SpiceDB."""

    resource_type: str
    resource_id: str
    relation: str
    subject_type: str
    subject_id: str


class GraphQLOperationError(AssertionError):
    """Preserves public GraphQL facts without coupling assertions to wording."""

    __slots__ = ("errors", "partial_data", "status_code")

    def __init__(
        self,
        errors: Sequence[object],
        status_code: int,
        *,
        partial_data: bool = False,
    ) -> None:
        self.partial_data = partial_data
        self.errors = tuple(
            require_mapping(error, "GraphQL error") for error in errors
        )
        self.status_code = status_code
        super().__init__(f"GraphQL operation failed: {list(self.errors)}")

    def require_search_rejection(self) -> None:
        """Check the public scope refusal only alongside a successful owner probe."""
        assert self.status_code == 200 and not self.partial_data
        assert len(self.errors) == 1
        (denial,) = self.errors
        assert denial.get("path") == ["documentSearch"]
        code = require_mapping(denial.get("extensions"), "extensions").get(
            "code"
        )
        assert code in ("REQUEST_FAILED", "DESTINATION_UNAVAILABLE")

    def require_forbidden(self, path: Sequence[str]) -> None:
        """Rejects outages and unrelated failures as evidence of authorization."""
        assert self.status_code == 200, (
            "Expected a GraphQL field denial, not a transport failure"
        )
        assert self.errors, "Expected at least one GraphQL authorization error"
        expected = tuple(path)
        for error in self.errors:
            extensions = require_mapping(
                error.get("extensions"), "GraphQL error extensions"
            )
            assert extensions.get("code") == "FORBIDDEN", (
                "Expected the public FORBIDDEN authorization code"
            )
            actual = tuple(
                require_sequence(error.get("path"), "GraphQL error path")
            )
            assert actual == expected, (
                "Authorization error belongs to a different GraphQL field"
            )


class GatewayClient:
    """Small GraphQL client that fails on both transport and field errors."""

    __slots__ = ("_client",)

    def __init__(self, *, read_timeout: float = 30.0) -> None:
        # Authentication and body-limit rejections may intentionally stop
        # reading request bodies, so boundary tests must not reuse the socket.
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, read=read_timeout),
            verify=gateway_tls_context(),
            limits=httpx.Limits(max_keepalive_connections=0),
        )

    async def close(self) -> None:
        """Releases the shared HTTP connection pool."""
        await self._client.aclose()

    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
        *,
        trace_id: str | None = None,
    ) -> dict[str, object]:
        """Executes one authenticated GraphQL operation."""
        response = await self.request(
            token,
            query,
            variables,
            trace_id=trace_id,
        )
        try:
            decoded = _JSON.validate_json(response.content)
        except ValueError:
            response.raise_for_status()
            raise AssertionError("GraphQL response is not JSON") from None
        body = require_mapping(decoded, "GraphQL response")
        errors = body.get("errors")
        if errors:
            raise GraphQLOperationError(
                require_sequence(errors, "GraphQL errors"),
                response.status_code,
                partial_data=body.get("data")
                not in (None, {"documentSearch": None}),
            )
        response.raise_for_status()
        return require_mapping(body.get("data"), "GraphQL response data")

    async def request(
        self,
        token: str | None,
        query: str,
        variables: Mapping[str, object] | None = None,
        *,
        trace_id: str | None = None,
    ) -> httpx.Response:
        """Returns the raw authenticated response for boundary assertions."""
        headers: dict[str, str] = {}
        if token is not None:
            headers["authorization"] = f"Bearer {token}"
        if trace_id is not None:
            headers["traceparent"] = f"00-{trace_id}-0123456789abcdef-01"
        return await self._client.post(
            GATEWAY_URL,
            headers=headers,
            json={"query": query, "variables": variables or {}},
        )

    async def ready(self, token: str) -> bool | None:
        """Waits for the authenticated model catalog before testing dependent APIs."""
        data = await self.execute(
            token,
            "query { __typename scribeModels { defaultModel models { alias } } }",
        )
        catalog = require_mapping(
            data.get("scribeModels"), "Scribe model catalog"
        )
        default = catalog.get("defaultModel")
        models = require_sequence(catalog.get("models"), "Scribe models")
        if not isinstance(default, str) or not default:
            return None
        return (
            True
            if any(
                require_mapping(model, "Scribe model").get("alias") == default
                for model in models
            )
            else None
        )

    async def gol_authoring_ready(self, token: str) -> bool | None:
        """Waits for the Registry catalog and the actor's live creation grant."""
        data = await self.execute(
            token,
            "query { golOntologies(limit: 1) { ontologyId } golOntologyCanManage(action: CREATE) }",
        )
        return (
            True
            if (
                isinstance(data.get("golOntologies"), list)
                and data.get("golOntologyCanManage") is True
            )
            else None
        )


def _serialize(message: object) -> bytes:
    """Serializes generated protobufs behind a stable grpcio callback."""
    if not isinstance(message, Message):
        raise TypeError("Registry request must be a protobuf message")
    return message.SerializeToString()


def _pipeline(data: bytes) -> registry_pb2.Pipeline:
    """Deserializes one Registry runtime pipeline."""
    return registry_pb2.Pipeline.FromString(data)


class RegistryFixtures:
    """Reads pipeline pins; ontology writes always pass through Gateway."""

    __slots__ = ("_channel",)

    def __init__(self) -> None:
        files = identity_files()
        credentials = grpc.ssl_channel_credentials(
            root_certificates=files["identity/gateway/ca.pem"],
            private_key=files["identity/gateway/key.pem"],
            certificate_chain=files["identity/gateway/cert.pem"],
        )
        self._channel = grpc.aio.secure_channel(REGISTRY_TARGET, credentials)

    async def close(self) -> None:
        """Closes the Registry HTTP/2 channel."""
        await self._channel.close()

    async def get_runtime_pipeline(
        self, revision_id: str, *, tenant_id: str = TENANT_ID
    ) -> bytes:
        """Verifies the exact revision Vision will resolve at startup."""
        response = await self._channel.unary_unary(
            "/galadril.registry.v1.Registry/GetRuntimePipeline",
            request_serializer=_serialize,
            response_deserializer=_pipeline,
        )(
            registry_pb2.GetRuntimePipelineRequest(
                tenant_id=tenant_id,
                pipeline_id=PIPELINE_ID,
                revision_id=revision_id,
            )
        )
        if response.pipeline_id != PIPELINE_ID:
            raise AssertionError("Registry returned the wrong runtime pipeline")
        if response.head_revision_id != revision_id:
            raise AssertionError("Registry returned a mutable runtime revision")
        return response.definition_json


def canonical_spicedb_object_id(value: str) -> str:
    """Matches the production injective encoding for SpiceDB object IDs."""
    encoded = bytearray()
    for byte in value.encode("utf-8"):
        if (
            48 <= byte <= 57
            or 65 <= byte <= 90
            or 97 <= byte <= 122
            or byte in b"/_|-+"
        ):
            encoded.append(byte)
        else:
            encoded.extend(f"={byte:02X}".encode("ascii"))
    return encoded.decode("ascii")


def _relationship(spec: RelationshipSpec) -> Relationship:
    """Builds one generated SpiceDB relationship from a typed fixture."""
    return Relationship(
        resource=ObjectReference(
            object_type=spec.resource_type,
            object_id=canonical_spicedb_object_id(spec.resource_id),
        ),
        relation=spec.relation,
        subject=SubjectReference(
            object=ObjectReference(
                object_type=spec.subject_type,
                object_id=canonical_spicedb_object_id(spec.subject_id),
            )
        ),
    )


class SpiceDBProbe:
    """Writes test principals and verifies the resulting authorization graph."""

    __slots__ = ("_client",)

    def __init__(self) -> None:
        credentials = grpc.composite_channel_credentials(
            grpc.local_channel_credentials(grpc.LocalConnectionType.LOCAL_TCP),
            grpc.access_token_call_credentials(SPICEDB_TOKEN),
        )
        self._client = AsyncClient(SPICEDB_TARGET, credentials)

    async def touch(self, *specs: RelationshipSpec) -> None:
        """Creates exact fixture relationships idempotently."""
        await self._client.WriteRelationships(
            WriteRelationshipsRequest(
                updates=[
                    RelationshipUpdate(
                        operation=(
                            RelationshipUpdate.Operation.OPERATION_TOUCH
                        ),
                        relationship=_relationship(spec),
                    )
                    for spec in specs
                ]
            )
        )

    async def delete(self, spec: RelationshipSpec) -> None:
        """Remove one fixture grant without exposing its write revision."""
        await self.delete_fenced(spec)

    async def delete_fenced(self, spec: RelationshipSpec) -> str:
        """Removes one fixture grant before least-privilege assertions."""
        receipt = await self._client.WriteRelationships(
            WriteRelationshipsRequest(
                updates=[
                    RelationshipUpdate(
                        operation=(
                            RelationshipUpdate.Operation.OPERATION_DELETE
                        ),
                        relationship=_relationship(spec),
                    )
                ]
            )
        )
        if not receipt.written_at.token.strip():
            raise AssertionError("Missing revocation fence")
        return receipt.written_at.token

    async def allowed(
        self,
        *,
        resource_type: str,
        resource_id: str,
        permission: str,
        user_id: str,
        canonical_resource: bool = False,
    ) -> bool:
        """Check the latest fully consistent graph for ordinary fixture assertions."""
        return await self.allowed_since(
            resource_type=resource_type,
            resource_id=resource_id,
            permission=permission,
            user_id=user_id,
            canonical_resource=canonical_resource,
            minimum_revision=None,
        )

    async def allowed_since(
        self,
        *,
        resource_type: str,
        resource_id: str,
        permission: str,
        user_id: str,
        canonical_resource: bool = False,
        minimum_revision: str | None,
    ) -> bool:
        """Check the latest graph or require the opaque revision of a completed write."""
        consistency = Consistency(fully_consistent=True)
        if minimum_revision is not None:
            if not minimum_revision.strip():
                raise ValueError("Missing revision")
            consistency = Consistency()
            consistency.at_least_as_fresh.token = minimum_revision
        object_id = (
            resource_id
            if canonical_resource
            else canonical_spicedb_object_id(resource_id)
        )
        response = await self._client.CheckPermission(
            CheckPermissionRequest(
                consistency=consistency,
                resource=ObjectReference(
                    object_type=resource_type,
                    object_id=object_id,
                ),
                permission=permission,
                subject=SubjectReference(
                    object=ObjectReference(
                        object_type="user",
                        object_id=canonical_spicedb_object_id(user_id),
                    )
                ),
            )
        )
        # A conditional or incomplete check cannot witness a revocation.
        if not response.checked_at.token.strip():
            raise AssertionError("SpiceDB check missing revision")
        if (
            response.permissionship
            == CheckPermissionResponse.PERMISSIONSHIP_HAS_PERMISSION
        ):
            return True
        if (
            response.permissionship
            == CheckPermissionResponse.PERMISSIONSHIP_NO_PERMISSION
        ):
            return False
        raise AssertionError("SpiceDB check indeterminate")

    async def source_raw_id(self, entity_id: str) -> str | None:
        """Reads the derived entity's exact raw lineage edge."""
        async with aclosing(self._entity_sources(entity_id)) as sources:
            return await anext(sources, None)

    async def entity_source_raw_ids(self, entity_id: str) -> frozenset[str]:
        """Read all raw lineage edges for a derived entity."""
        return frozenset(
            [source async for source in self._entity_sources(entity_id)]
        )

    async def _entity_sources(self, entity_id: str) -> AsyncGenerator[str]:
        stream = self._client.ReadRelationships(
            ReadRelationshipsRequest(
                consistency=Consistency(fully_consistent=True),
                relationship_filter=RelationshipFilter(
                    resource_type="entity_state",
                    optional_resource_id=canonical_spicedb_object_id(
                        f"{TENANT_ID}/{entity_id}"
                    ),
                    optional_relation="source",
                ),
            )
        )
        async for response in stream:
            relationship = response.relationship
            if relationship.subject.object.object_type == "raw":
                yield relationship.subject.object.object_id

    async def event_sources(self) -> dict[str, str]:
        """Reads the complete event-to-raw lineage graph for this isolated tenant."""
        sources: dict[str, str] = {}
        stream = self._client.ReadRelationships(
            ReadRelationshipsRequest(
                consistency=Consistency(fully_consistent=True),
                relationship_filter=RelationshipFilter(
                    resource_type="event", optional_relation="source"
                ),
            )
        )
        prefix = f"{TENANT_ID}/"
        async for response in stream:
            relation = response.relationship
            event = relation.resource.object_id
            raw = relation.subject.object.object_id
            if event.startswith(prefix) and raw.startswith(prefix):
                sources[event] = raw
        return sources


async def seed_users() -> None:
    """Provisions fixture identities and explicit clearances independently of roles."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        await connection.execute(
            """
            INSERT INTO iam_users (tenant_id, user_id)
            VALUES (%s, %s), (%s, %s), (%s, %s), (%s, %s)
            ON CONFLICT (tenant_id, user_id) DO UPDATE
            SET is_active = TRUE, deleted_at = NULL, updated_at = NOW()
            """,
            (
                TENANT_ID,
                UPLOADER_ID,
                TENANT_ID,
                OUTSIDER_ID,
                "isolated_e2e_tenant",
                UPLOADER_ID,
                "other_tenant",
                UPLOADER_ID,
            ),
        )

        await connection.execute(
            """
            INSERT INTO iam_ifc_clearances (tenant_id, user_id, classification, compartments)
            VALUES (%s, %s, 3, ARRAY['Legal','Mailbox']),
                   (%s, %s, 0, ARRAY[]::TEXT[]),
                   (%s, %s, 3, ARRAY['Legal','Mailbox']),
                   (%s, %s, 3, ARRAY['Legal','Mailbox'])
            ON CONFLICT (tenant_id, user_id) DO UPDATE
            SET classification=EXCLUDED.classification, compartments=EXCLUDED.compartments
            """,
            (
                TENANT_ID,
                UPLOADER_ID,
                TENANT_ID,
                OUTSIDER_ID,
                "isolated_e2e_tenant",
                UPLOADER_ID,
                "other_tenant",
                UPLOADER_ID,
            ),
        )


async def seed_public_clearances(*user_ids: str) -> None:
    """Grants Public clearance through the isolated database fixture authority."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        await connection.execute(
            """
            INSERT INTO iam_ifc_clearances (tenant_id, user_id, classification, compartments)
            SELECT %s, subject.user_id, 0, ARRAY[]::TEXT[]
            FROM unnest(%s::TEXT[]) AS subject(user_id)
            ON CONFLICT (tenant_id, user_id) DO NOTHING
            """,
            (TENANT_ID, list(user_ids)),
        )


class PipelineExecutionError(AssertionError):
    """Reports a durable failure for a pipeline with retries disabled."""

    diagnostic: Failure | None = None


def require_pipeline_execution_not_failed(
    rows: Sequence[tuple[object, object, object]],
) -> None:
    """Raises the first durable step failure with its persisted reason."""
    for step, status, error in rows:
        if str(status) == "failed":
            reason = str(error) if error is not None else "unspecified error"
            raise PipelineExecutionError(
                f"Vision pipeline execution failed: {step}: {reason}"
            )


def _database_count(value: object) -> int:
    """Checks the integer produced by a PostgreSQL COUNT expression."""
    if type(value) is not int:
        raise AssertionError("PostgreSQL count must be an integer")
    return value


async def fetch_probe_rows(
    cursor: psycopg.AsyncCursor[tuple[object, ...]],
) -> Sequence[tuple[object, ...]]:
    """Treat driver values as opaque until the query's result is checked."""
    return await cursor.fetchall()


async def prepare_ray_journal(
    *, database: str, owner: str, password: str, schema: bytes
) -> None:
    """Install the isolated controller-only Ray journal for a Vision test."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, autocommit=True
    ) as host:
        await host.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(owner), sql.Literal(password)
            )
        )
        await host.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(database), sql.Identifier(owner)
            )
        )
        await host.execute(
            sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(
                sql.Identifier(database)
            )
        )

    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, user=owner, password=password, dbname=database
    ) as connection:
        await connection.execute(schema, prepare=False)


async def delivery_rejected(tenant: str, object_key: str) -> bool:
    """Check that the Gateway recorded a terminal schema rejection."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """SELECT ticket->>'state', ticket->>'reason'
               FROM ingestion_uploads WHERE tenant_id=%s AND object_key=%s""",
            (tenant, object_key),
        )
        return await cursor.fetchone() == ("rejected", "invalid_records")


async def delivery_settled(tenant: str, object_key: str) -> bool | None:
    """Wait for the exact journal entry after the broker acknowledgement."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """SELECT ticket->>'state', jsonb_array_length(ticket->'delivery_hash')
               FROM ingestion_uploads WHERE tenant_id=%s AND object_key=%s""",
            (tenant, object_key),
        )
        return True if await cursor.fetchone() == ("published", 32) else None


async def read_pipeline_state() -> DerivedPipelineState | None:
    """Returns terminal DB state only when all steps and authz outbox completed."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT state.entity_id, state.state_value
            FROM entity_states AS state
            JOIN eskg_events AS event
              ON event.tenant_id = state.tenant_id
             AND event.event_id = state.event_id
             AND event.event_time = state.event_time
            WHERE state.tenant_id = %s AND state.state_type = 'E2E_OBSERVATION'
            ORDER BY state.event_time DESC
            LIMIT 1
            """,
            (TENANT_ID,),
        )
        entity_row: tuple[object, ...] | None = await cursor.fetchone()
        executions_cursor = await connection.execute(
            """
            SELECT step, status, correlation_id, error
            FROM pipeline_executions
            WHERE tenant_id = %s AND pipeline LIKE %s
            """,
            (TENANT_ID, f"%/{PIPELINE_ID}/%"),
        )
        execution_rows = await fetch_probe_rows(executions_cursor)
        outbox_cursor = await connection.execute(
            "SELECT COUNT(*) FROM authz_outbox WHERE tenant_id = %s",
            (TENANT_ID,),
        )
        outbox_row: tuple[object, ...] | None = await outbox_cursor.fetchone()
    require_pipeline_execution_not_failed(
        [(row[0], row[1], row[3]) for row in execution_rows]
    )
    if (
        entity_row is None
        or outbox_row is None
        or _database_count(outbox_row[0]) != 0
    ):
        return None
    completed_steps = frozenset(
        str(row[0]) for row in execution_rows if str(row[1]) == "completed"
    )
    if completed_steps != frozenset({"infer", "resolve", "sink"}):
        return None
    correlation_ids = {str(row[2]) for row in execution_rows}
    if len(correlation_ids) != 1:
        return None
    entity_id = str(entity_row[0])
    state_value = require_mapping(entity_row[1], "entity state")
    correlation_id = next(iter(correlation_ids))
    return DerivedPipelineState(
        entity_id=entity_id,
        state_value=state_value,
        correlation_id=correlation_id,
        completed_steps=completed_steps,
    )


def _trial_failure_reason(error: object) -> tuple[str, Failure | None]:
    """Keep the diagnostic phase without exposing occurrence IDs or payloads."""
    if not isinstance(error, str) or not error.lstrip().startswith("{"):
        return ("unspecified error" if error is None else str(error)), None
    try:
        failure = Failure.model_validate_json(error)
    except ValidationError:
        return "invalid failure diagnostic", None
    return f"{failure.code.value} phase={failure.phase.value}", failure


def bounded_failure(error: object) -> str:
    """Expose only validated phase and failure code from persisted diagnostics."""
    if not isinstance(error, str) or not error.lstrip().startswith("{"):
        return "unspecified error"
    reason, _ = _trial_failure_reason(error)
    return reason


async def read_trial_states(
    expected: int,
) -> tuple[tuple[str, str, str, Mapping[str, object]], ...]:
    """Reports a failed empirical command before waiting for its derived state."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT entity_id, event_id, state_value->>'source_field', state_value
            FROM entity_states
            WHERE tenant_id = %s AND state_value->>'label' = 'trial-participant'
            """,
            (TENANT_ID,),
        )
        rows = await fetch_probe_rows(cursor)
        outbox = await connection.execute(
            "SELECT COUNT(*) FROM authz_outbox WHERE tenant_id = %s",
            (TENANT_ID,),
        )
        outbox_row: tuple[object, ...] | None = await outbox.fetchone()
        failures = await connection.execute(
            """
            SELECT step, status, error
            FROM pipeline_executions
            WHERE tenant_id = %s AND pipeline LIKE %s AND status = 'failed'
              AND step IN ('empirical_infer', 'empirical_resolve', 'empirical_sink')
            ORDER BY created_at
            LIMIT 1
            """,
            (TENANT_ID, f"%/{PIPELINE_ID}/%"),
        )
        failure: tuple[object, ...] | None = await failures.fetchone()
    pending = outbox_row[0] if outbox_row is not None else None
    progress = (
        f"states={len(rows)}/{expected} "
        f"authz_outbox={pending if type(pending) is int else 'unknown'}"
    )
    if failure is not None:
        step, status, error = failure
        reason, diagnostic = _trial_failure_reason(error)
        try:
            require_pipeline_execution_not_failed(
                ((step, status, f"{reason} {progress}"),)
            )
        except PipelineExecutionError as terminal:
            terminal.diagnostic = diagnostic
            raise
    if len(rows) > expected:
        raise PipelineExecutionError("Vision duplicated randomized-trial rows")
    if len(rows) < expected or _database_count(pending) != 0:
        raise RuntimeError(f"Trial progress: {progress}")
    return tuple(
        (
            str(entity),
            str(event),
            str(source),
            require_mapping(state, "trial state"),
        )
        for entity, event, source, state in rows
    )


async def causal_upload_committed(source_key: str) -> bool:
    """Release the next observation only after this sink and its grants settle."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT step, status, error, NOT EXISTS (
                SELECT 1 FROM authz_outbox WHERE tenant_id = %s
            )
            FROM pipeline_executions
            WHERE tenant_id = %s AND pipeline LIKE %s
              AND (status = 'failed' OR (
                  step = 'sink' AND status = 'completed'
                  AND result->'output'->'record'->>'storage_path' = %s
              ))
            """,
            (
                TENANT_ID,
                TENANT_ID,
                f"%/{PIPELINE_ID}/%",
                f"s3://lake/{source_key}",
            ),
        )
        rows = await fetch_probe_rows(cursor)
    require_pipeline_execution_not_failed(
        [(step, status, error) for step, status, error, _ in rows]
    )
    return len(rows) == 1 and rows[0][3] is True


@dataclass(frozen=True, slots=True)
class SourceObservation:
    """Reference values from one local capture, never read from the sink."""

    digest: str
    utc_ms: int
    role: str
    signal: float
    outcome: float

    def matches(self, evidence: tuple[object, ...]) -> bool:
        """Require the original evidence, allowing one binary32 relative unit."""
        if len(evidence) != 7:
            return False
        (
            digest,
            stamp,
            role,
            signal,
            outcome,
            projected_signal,
            projected_outcome,
        ) = evidence
        return (
            digest == self.digest
            and isinstance(stamp, Decimal)
            and stamp == self.utc_ms
            and role == self.role
            and isinstance(signal, float)
            and abs(signal - self.signal) <= self.signal * 2**-23
            and isinstance(outcome, float)
            and abs(outcome - self.outcome) <= self.outcome * 2**-23
            and isinstance(projected_signal, float)
            and projected_signal == signal
            and isinstance(projected_outcome, float)
            and projected_outcome == outcome
        )


async def verify_source_times(
    expected: Mapping[str, SourceObservation],
) -> None:
    """Compare source, stored scalars and the exact GOL state projection.

    Raises:
        PipelineExecutionError: If bytes, event identity, origin, roles or
            timestamps differ across any hop in the isolated test tenant.
    """
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT run.result #>> '{output,record,storage_path}',
                   run.result #>> '{output,record,payload_ref,content_hash}',
                   EXTRACT(EPOCH FROM state.event_time) * 1000,
                   state.state_value->>'source_field',
                   (state.state_value #>> '{scalar_evidence,signal}')::double precision,
                   (state.state_value->>'confidence')::double precision,
                   (state.state_value #>> '{gol_state_value,scalar_values,0}')::double precision,
                   (state.state_value #>> '{gol_state_value,confidence}')::double precision
            FROM pipeline_executions AS run
            JOIN eskg_events AS event ON event.tenant_id = run.tenant_id
              AND event.properties->>'record_id' = run.result #>> '{output,record,record_id}'
              AND event.properties->>'gol_receipt' <> ''
            JOIN entity_states AS state ON state.tenant_id = event.tenant_id
              AND state.event_id = event.event_id
              AND state.event_time = event.event_time
              AND state.state_type = 'E2E_OBSERVATION'
              AND state.state_value->>'gol_state_receipt' <> ''
              AND state.state_value #>> '{gol_state_value,tenant_id}' = state.tenant_id
              AND state.state_value #>> '{gol_state_value,event_id}' = state.event_id
              AND state.state_value #>> '{gol_state_value,entity_id}' = state.entity_id
              AND state.state_value #>> '{gol_state_value,state_type}' = state.state_type
              AND (state.state_value #>> '{gol_state_value,event_time}')::timestamptz = state.event_time
              AND state.state_value #> '{gol_state_value,scalar_names}' = '["signal"]'::jsonb
              AND jsonb_array_length(state.state_value #> '{gol_state_value,scalar_values}') = 1
            WHERE run.tenant_id = %s
              AND split_part(run.pipeline, '/', 1) = run.tenant_id
              AND split_part(run.pipeline, '/', 2) = %s
              AND run.step = 'sink' AND run.status = 'completed'
              AND run.result #>> '{output,record,storage_path}' = ANY(%s)
              AND run.result #>> '{output,record,source}' = 'e2e_measured'
              AND run.result #>> '{output,record,payload_ref,hash_algorithm}' = 'SHA256'
              AND run.result #>> '{output,record,quality,attributes,event_time_source}' = 'source_payload'
              AND (run.result #>> '{output,record,timestamp}')::timestamptz = state.event_time
            """,
            (TENANT_ID, PIPELINE_ID, list(expected)),
        )
        rows = await fetch_probe_rows(cursor)
    missing = dict(expected)
    for row in rows:
        path = row[0]
        observation = missing.pop(path, None) if isinstance(path, str) else None
        if observation is None or not observation.matches(row[1:]):
            raise PipelineExecutionError("Inconsistent measured source lineage")
    if len(expected) != 36 or missing:
        raise PipelineExecutionError("Incomplete measured source lineage")


async def read_causal_cohort(
    *, subjects: int = 30, measured: bool = False
) -> str | None:
    """Waits for resolved cohorts within Amarth's closed one-second buckets."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT state_value->>'source_field', entity_id,
                   state_value->>'licorne_identity_id', COUNT(*)
            FROM entity_states
            WHERE tenant_id = %s
              AND state_value->>'source_field' IN ('alpha', 'decoy')
            GROUP BY 1, 2, 3
            """,
            (TENANT_ID,),
        )
        rows = await fetch_probe_rows(cursor)
        failure_cursor = await connection.execute(
            """
            SELECT step, status, error FROM pipeline_executions
            WHERE tenant_id = %s AND pipeline LIKE %s
              AND status = 'failed'
            ORDER BY created_at
            LIMIT 1
            """,
            (TENANT_ID, f"%/{PIPELINE_ID}/%"),
        )
        failure: tuple[object, ...] | None = await failure_cursor.fetchone()
        if failure is not None:
            step, status, error = failure
            require_pipeline_execution_not_failed(((step, status, error),))
        completed_cursor = await connection.execute(
            """
            SELECT COUNT(*) FROM pipeline_executions
            WHERE tenant_id = %s AND step = 'sink'
              AND status = 'completed'
              AND result->'output'->'record'->>'storage_path'
                  LIKE %s
            """,
            (
                TENANT_ID,
                "%/e2e-record-%.json" if measured else "%/e2e-record-%.txt",
            ),
        )
        completed_row: (
            tuple[object, ...] | None
        ) = await completed_cursor.fetchone()
        outbox_cursor = await connection.execute(
            "SELECT COUNT(*) FROM authz_outbox WHERE tenant_id = %s",
            (TENANT_ID,),
        )
        outbox_row: tuple[object, ...] | None = await outbox_cursor.fetchone()
        alignment_cursor = await connection.execute(
            """
            SELECT COUNT(DISTINCT state.event_id),
                   MAX(ABS(EXTRACT(EPOCH FROM
                       embedding.created_at - state.event_time))),
                   MAX(state.event_time) <= date_trunc('second', clock_timestamp())
            FROM entity_states AS state
            JOIN entity_embeddings AS embedding
              ON embedding.tenant_id = state.tenant_id
             AND embedding.entity_id = state.entity_id
             AND embedding.metadata->>'event_id' = state.event_id
            WHERE state.tenant_id = %s
              AND state.state_value->>'source_field' = 'alpha'
            """,
            (TENANT_ID,),
        )
        alignment: tuple[object, ...] | None = await alignment_cursor.fetchone()
    observed: dict[str, set[tuple[str, str | None]]] = {
        "alpha": set(),
        "decoy": set(),
    }
    counts = {"alpha": 0, "decoy": 0}
    for cohort, entity_id, identity_id, count in rows:
        if isinstance(cohort, str) and cohort in observed:
            if identity_id is not None and not isinstance(identity_id, str):
                raise AssertionError("Causal fixture identity must be text")
            observed[cohort].add((str(entity_id), identity_id))
            counts[cohort] += _database_count(count)
    if counts != {"alpha": subjects, "decoy": 6}:
        raise AssertionError(
            f"Causal fixture needs {subjects} alpha and 6 decoy states: {counts}"
        )
    if (
        completed_row is None
        or _database_count(completed_row[0]) != subjects + 6
    ):
        raise AssertionError(
            f"Causal fixture has incomplete sink results: {completed_row}"
        )
    if outbox_row is None or _database_count(outbox_row[0]) != 0:
        raise AssertionError(
            f"Causal fixture authz outbox is pending: {outbox_row}"
        )
    if alignment is None:
        raise AssertionError("Causal fixture has no embedding alignment")
    event_count, time_delta, latest_bucket_closed = alignment
    if _database_count(event_count) != subjects or (
        not isinstance(time_delta, (int, float, Decimal))
        or float(time_delta) > 0.001
    ):
        raise AssertionError(
            f"Causal fixture embeddings are not event-time aligned: {alignment}"
        )
    if latest_bucket_closed is not True:
        return None
    alpha = observed["alpha"]
    decoy = observed["decoy"]
    if len(alpha) != 1 or len(decoy) != 1:
        raise AssertionError(
            f"LI-ESKG split a deterministic cohort: {observed}"
        )
    alpha_entity, alpha_identity = next(iter(alpha))
    decoy_entity, decoy_identity = next(iter(decoy))
    if (
        alpha_entity == decoy_entity
        or alpha_identity is None
        or decoy_identity is None
        or alpha_identity == decoy_identity
    ):
        raise AssertionError(f"LI-ESKG merged distinct cohorts: {observed}")
    return alpha_entity


def _publish_causal_command(command: PipelineCommand, trace_id: str) -> None:
    """Publishes a validated on-demand command to Vision's causal pool."""
    producer = Producer({"bootstrap.servers": "127.0.0.1:19092"})
    delivery_errors: list[str] = []

    def on_delivery(error: KafkaError | None, message: KafkaMessage) -> None:
        if error is not None:
            delivery_errors.append(str(error))

    producer.produce(
        "pipeline.commands.causal.v1",
        key=str(command.event_id),
        value=command.model_dump_json(),
        headers=[
            (
                "traceparent",
                f"00-{trace_id}-0123456789abcdef-01",
            )
        ],
        on_delivery=on_delivery,
    )
    if producer.flush(10.0) != 0 or delivery_errors:
        raise AssertionError(
            f"Causal command was not acknowledged by Kafka: {delivery_errors}"
        )


type WorkerRequest = Callable[
    [str, Mapping[str, object]], Awaitable[Mapping[str, object]]
]


def _optional_text(response: Mapping[str, object], key: str) -> str | None:
    """Keep non-text wire values out of opaque identifiers."""
    value = response.get(key)
    return value if isinstance(value, str) else None


def _worker_token(response: Mapping[str, object], key: str) -> str:
    value = _optional_text(response, key)
    if not value:
        raise AssertionError(f"Missing GOL worker field {key}")
    return value


@dataclass(frozen=True, slots=True)
class CausalScope:
    """Published command scope shared by the dispatch and result probes."""

    tenant: str = TENANT_ID
    pipeline: str = PIPELINE_ID
    revision: str | None = None
    step: str = "causal"
    target: str = "e2e.lifecycle::E2EObservation"

    def require_pipeline(self, pipeline: str) -> None:
        """Reject foreign or stale results before processing any handoff."""
        tenant, name, revision = pipeline.split("/")
        if (
            (tenant, name) != (self.tenant, self.pipeline)
            or not revision
            or (self.revision is not None and revision != self.revision)
        ):
            raise AssertionError("Causal pipeline differs from the publication")


_LIFECYCLE_SCOPE = CausalScope()


@asynccontextmanager
async def _causal_transfer(
    authorize: WorkerRequest,
    source_key: str,
    pipeline: str,
    lineage: str,
    command_id: UUID,
    scope: CausalScope,
) -> AsyncGenerator[str, None]:
    """Exchange write provenance for an exact, live Kafka handoff."""
    tenant, pipeline_id, revision = pipeline.split("/")
    scope.require_pipeline(pipeline)
    resource = {
        "tenantId": tenant,
        "pipelineId": pipeline_id,
        "pipelineRevisionId": revision,
        "sourceObjectId": f"raw:{source_key}",
        "blockId": scope.step,
    }
    # Dispatch owns the write receipt. Only the recipient can claim the
    # causal command with the new handoff, even during concurrent delivery.
    dispatch_id = uuid5(command_id, "dispatch")
    resumed = await authorize(
        "runtime",
        {**resource, "lineage": lineage, "commandId": str(dispatch_id)},
    )
    admitted = {**resource, "admission": _worker_token(resumed, "admission")}
    target = scope.target
    lease = await authorize("runtime", {**admitted, "metadataTarget": target})
    context = {
        **admitted,
        "contextId": _worker_token(lease, "contextId"),
        "generationId": _worker_token(lease, "generationId"),
    }
    effect = {
        "operation": "transfer",
        "target": target,
        "destination": "kafka",
        "purpose": "pipeline_dispatch",
        "handoff": {"blockId": scope.step, "commandId": str(command_id)},
    }
    decision = await authorize("effect", {**context, "effects": [effect]})
    if decision.get("allowed") is not True:
        raise AssertionError("Gateway refused causal dispatch")
    permit = _worker_token(decision, "permit")
    succeeded = False
    try:
        (receipt,) = require_sequence(decision.get("receipts"), "GOL receipts")
        if not isinstance(receipt, str) or not receipt or receipt == lineage:
            raise AssertionError("Missing command-specific GOL handoff")
        yield receipt
        succeeded = True
    finally:
        settled = await authorize(
            "effect", {**context, "completion": permit, "succeeded": succeeded}
        )
        if settled.get("allowed") is not True:
            raise AssertionError("Gateway refused transfer completion")


async def publish_causal_command(
    entity_id: str,
    *,
    source_key: str,
    trace_id: str,
    authorize: WorkerRequest,
    scope: CausalScope = _LIFECYCLE_SCOPE,
    event: str | None = None,
) -> str:
    """Continues one source upload's lineage into real Amarth work."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT run.pipeline, run.result, run.correlation_id,
                   event.properties->>'gol_receipt'
            FROM pipeline_executions AS run
            JOIN eskg_events AS event ON event.tenant_id = run.tenant_id
              AND event.properties->>'record_id' = run.result->'output'->'record'->>'record_id'
            WHERE run.tenant_id = %s
              AND run.step = 'sink' AND run.status = 'completed'
              AND run.result->'output'->'record'->>'storage_path' = %s
              AND (%s OR event.event_id = %s)
            LIMIT 2
            """,
            (scope.tenant, f"s3://lake/{source_key}", event is None, event),
        )
        rows = await fetch_probe_rows(cursor)
    if len(rows) != 1:
        raise AssertionError("Completed sink lineage is missing or ambiguous")
    (row,) = rows
    sink_result = StepResult.model_validate(row[1])
    record = sink_result.output.get("record")
    storage_path = (
        record.get("storage_path") if isinstance(record, dict) else None
    )
    if (
        sink_result.tenant_id != scope.tenant
        or sink_result.pipeline != row[0]
        or sink_result.correlation_id != UUID(str(row[2]))
        or sink_result.step_type is not StepType.SINK
        or sink_result.status is not EventStatus.COMPLETED
        or not isinstance(row[3], str)
        or not row[3]
        or not isinstance(storage_path, str)
        or urlsplit(storage_path).path.removeprefix("/") != source_key
    ):
        raise AssertionError(
            "Completed sink result lacks the expected input scope"
        )
    correlation_id = sink_result.correlation_id
    command = PipelineCommand(
        event_id=uuid5(correlation_id, _CAUSAL_COMMAND_LABEL),
        correlation_id=correlation_id,
        causation_id=sink_result.event_id,
        tenant_id=scope.tenant,
        entity_id=entity_id,
        pipeline=sink_result.pipeline,
        step=scope.step,
        step_type=StepType.CAUSAL,
        resource_class=ResourceClass.CAUSAL,
        payload={"target": f"entity:{entity_id}", "record": record},
    )
    async with _causal_transfer(
        authorize,
        source_key,
        sink_result.pipeline,
        row[3],
        command.event_id,
        scope,
    ) as proof:
        signed = PipelineCommand.model_validate(
            {**command.model_dump(), "lineage": proof}
        )
        await asyncio.to_thread(_publish_causal_command, signed, trace_id)
    return str(correlation_id)


class CausalSkipped(AssertionError):
    """Carry the bound lookup key internally without printing it."""

    def __init__(self, cache_key: str, reason: str) -> None:
        if reason not in (
            "empty_slice",
            "insufficient_temporal_support",
            "unsupported_target",
        ):
            raise AssertionError("Unexpected Amarth skip reason")
        super().__init__(f"Amarth causal run did not succeed: skipped {reason}")
        self.cache_key = cache_key
        self.reason = reason


async def read_causal_state(
    entity_id: str,
    *,
    correlation_id: str | None = None,
    scope: CausalScope = _LIFECYCLE_SCOPE,
) -> dict[str, object] | None:
    """Read the Amarth analysis referenced by the entity's Vision command.

    With a correlation ID, wait for the exact command published by the fixture.
    Otherwise, use the latest recorded execution result for the entity. In
    either case the command and analysis belong to the same tenant and entity.
    """
    correlation = UUID(correlation_id) if correlation_id is not None else None
    command = (
        uuid5(correlation, _CAUSAL_COMMAND_LABEL)
        if correlation is not None
        else None
    )
    exact_command = command is not None
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        step_cursor = await connection.execute(
            """
            SELECT step, status, error, result FROM pipeline_executions
            WHERE tenant_id = %s AND step = %s
              AND ((%s AND correlation_id = %s AND command_id = %s)
                   OR (NOT %s AND result->>'entity_id' = %s))
            ORDER BY created_at DESC, command_id DESC LIMIT 1
            """,
            (
                scope.tenant,
                scope.step,
                exact_command,
                str(correlation) if correlation is not None else None,
                str(command) if command is not None else None,
                exact_command,
                entity_id,
            ),
        )
        step_row: tuple[object, ...] | None = await step_cursor.fetchone()
        if step_row is None:
            return None
        step, status, error, stored_result = step_row
        if status == "failed" and scope.revision is not None:
            reason, diagnostic = _trial_failure_reason(
                error
                if isinstance(error, str) and error.lstrip().startswith("{")
                else None
            )
            terminal = PipelineExecutionError(
                f"Vision pipeline execution failed: {scope.step}: {reason}"
            )
            if (
                exact_command
                and diagnostic is not None
                and "occurrence_id" in diagnostic.model_fields_set
            ):
                terminal.diagnostic = diagnostic
            raise terminal
        require_pipeline_execution_not_failed(((step, status, error),))
        if status != "completed":
            return None

        result = StepResult.model_validate(stored_result)
        if (
            result.tenant_id != scope.tenant
            or result.entity_id != entity_id
            or result.step != scope.step
            or result.step_type is not StepType.CAUSAL
            or result.status is not EventStatus.COMPLETED
            or (
                exact_command
                and (
                    result.command_id != command
                    or result.correlation_id != correlation
                )
            )
        ):
            raise AssertionError(
                "Vision causal result does not match the command scope"
            )
        scope.require_pipeline(result.pipeline)
        analysis = require_mapping(
            result.output.get("data"), "Vision causal output"
        )
        cache_key = analysis.get("cache_key")
        if not isinstance(cache_key, str) or not cache_key:
            raise AssertionError(
                "Vision causal result does not identify an analysis"
            )

        run_cursor = await connection.execute(
            """
            SELECT status, result_summary FROM causal_runs
            WHERE tenant_id = %s AND target = %s AND cache_key = %s
            """,
            (scope.tenant, f"entity:{entity_id}", cache_key),
        )
        run: tuple[object, ...] | None = await run_cursor.fetchone()
    if run is None:
        return None
    if run[0] == "skipped" and exact_command:
        envelope = require_mapping(run[1], "Amarth skip envelope")
        signed = require_mapping(envelope.get("gol_value"), "Amarth skip value")
        reason = signed.get("reason")
        receipt = envelope.get("gol_receipt")
        if (
            signed.get("cache_key") != cache_key
            or signed.get("target") != f"entity:{entity_id}"
            or signed.get("status") != "skipped"
            or analysis.get("status") != "skipped"
            or not isinstance(reason, str)
            or analysis.get("reason") != reason
            or not isinstance(receipt, str)
            or not 1 <= len(receipt) <= 65536
        ):
            raise AssertionError("Amarth skip evidence differs from command")
        raise CausalSkipped(cache_key, reason)
    if run[0] != "success":
        raise AssertionError(f"Amarth causal run did not succeed: {run[0]}")
    # A later success can replace a skipped row under the same cache key.
    # Only an explicit cache hit authorizes reusing that success here.
    if (
        analysis.get("status") == "skipped"
        and analysis.get("reason") != "cache_hit"
    ):
        raise AssertionError("Amarth abstention conflicts with cached success")
    envelope = require_mapping(run[1], "Amarth causal result envelope")
    signed = require_mapping(
        envelope.get("gol_value"), "signed Amarth causal result"
    )
    if (
        signed.get("cache_key") != cache_key
        or signed.get("target") != f"entity:{entity_id}"
    ):
        raise AssertionError(
            "Amarth evidence does not match the Vision causal result"
        )
    if signed.get("investigation") is not None:
        receipt = envelope.get("gol_receipt")
        if not isinstance(receipt, str) or not 1 <= len(receipt) <= 65536:
            raise AssertionError("Invalid study receipt size")
        print(f"E2E study receipt bytes={len(receipt)}", flush=True)
    estimate_columns = {
        "effect_size": "effect_sizes",
        "confidence_score": "confidence_scores",
        "time_lag_seconds": "lag_seconds",
        "p_value": "p_values",
        "q_value": "q_values",
        "stability": "stabilities",
        "supports_counterfactual": "counterfactual_flags",
    }
    return {
        **signed,
        **{
            key: int(str(signed[key]))
            for key in (
                "causal_links",
                "validated_effects",
                "entity_scope_size",
                "event_scope_size",
                "observation_count",
            )
        },
        "root_estimates": [
            dict(zip(estimate_columns, row, strict=True))
            for row in zip(
                *(
                    require_sequence(signed[column], column)
                    for column in estimate_columns.values()
                ),
                strict=True,
            )
        ],
    }


async def vision_database_ready() -> bool | None:
    """Confirms Vision completed its operational schema transaction."""
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN,
        connect_timeout=3,
        options="-c statement_timeout=3000",
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT to_regclass('public.entity_states'),
                   to_regclass('public.pipeline_executions'),
                   to_regclass('public.authz_outbox'),
                   (
                     SELECT COUNT(*) = 4
                     FROM pg_extension
                     WHERE extname = ANY(
                       ARRAY['age', 'postgis', 'timescaledb', 'vector']
                     )
                   ) AS required_extensions_ready,
                   EXISTS (
                     SELECT 1
                     FROM ag_catalog.ag_graph
                     WHERE name = %s
                       AND graphid = namespace::oid
                   ) AS graph_catalog_ready
            """,
            (POSTGRES_GRAPH_NAME,),
        )
        row: tuple[object, ...] | None = await cursor.fetchone()
    if (
        row is None
        or any(value is None for value in row[:3])
        or row[3] is not True
        or row[4] is not True
    ):
        return None
    return True


def _vision_consumer_groups_have_members(
    member_counts: Mapping[str, int],
    groups: tuple[str, ...],
) -> bool:
    """Requires every ingress and command group to have a live member."""
    return all(member_counts.get(group_id, 0) > 0 for group_id in groups)


def _query_vision_members(
    admin: _ConsumerGroupAdmin,
    groups: tuple[str, ...] = _VISION_CONSUMER_GROUPS,
) -> bool | None:
    """Read live membership through the typed subset of the Kafka admin API."""
    futures = admin.describe_consumer_groups(list(groups), request_timeout=3.0)
    member_counts: dict[str, int] = {}
    try:
        for group_id, future in futures.items():
            description = future.result(timeout=3.0)
            if not isinstance(description, _ConsumerGroupDescription):
                raise AssertionError("Kafka did not return a group description")
            members = description.members
            if not isinstance(members, list):
                raise AssertionError("Kafka group members must be a list")
            member_counts[group_id] = len(cast(list[object], members))
    except KafkaException:
        return None
    return (
        True
        if _vision_consumer_groups_have_members(member_counts, groups)
        else None
    )


def _vision_consumers_ready(
    groups: tuple[str, ...] = _VISION_CONSUMER_GROUPS,
) -> bool | None:
    """Query Redpanda for the live Vision consumer group membership."""
    return _query_vision_members(
        AdminClient(
            {
                "bootstrap.servers": "127.0.0.1:19092",
                "request.timeout.ms": 3000,
                "socket.timeout.ms": 3000,
            }
        ),
        groups,
    )


async def vision_runtime_ready(
    groups: tuple[str, ...] = _VISION_CONSUMER_GROUPS,
) -> bool:
    """Confirms both Vision schema initialization and Kafka membership.

    Raises:
        RuntimeError: A dependency is still unavailable within this probe.
    """
    try:
        database_ready = await vision_database_ready()
    except psycopg.errors.ConnectionTimeout as error:
        raise RuntimeError("Vision PostgreSQL connection timed out") from error

    if not database_ready:
        raise RuntimeError("Vision PostgreSQL schema is incomplete")
    if not await asyncio.to_thread(_vision_consumers_ready, groups):
        raise RuntimeError("Vision Kafka consumer groups are not ready")

    return True


def upload_declaration(
    content: bytes,
    name: str,
    mime: str = "text/plain",
    *,
    request_id: str | None = None,
) -> dict[str, object]:
    """Bind the byte identity before asking for the scoped capability."""
    return {
        "name": name,
        "size": len(content),
        "mime": mime,
        "checksum": base64.b64encode(hashlib.sha256(content).digest()).decode(),
        "idempotencyKey": request_id or str(uuid4()),
    }


RESERVE_UPLOAD = """
    mutation RequestUpload($group: String, $file: UploadDeclaration!) {
      requestStagingUpload(groupId: $group, declaration: $file) {
        uploadUrl stagingKey headers { name value }
      }
    }
"""


@dataclass(frozen=True, repr=False)
class StagingTicket:
    """Transport details are short lived and never belong in the test report."""

    key: str
    url: str
    headers: dict[str, str]

    async def put(self, content: bytes) -> int:
        """Use the same HTTPS ingress and signed headers as Studio."""
        parsed = urlsplit(self.url)
        assert parsed.scheme == "https"
        assert parsed.netloc == "127.0.0.1:18080"
        assert parsed.path.startswith("/staging/")
        async with httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=30
        ) as client:
            response = await client.put(
                self.url, content=content, headers=self.headers
            )
            return response.status_code


async def reserve_upload(
    gateway: GatewayClient,
    token: str,
    declaration: Mapping[str, object],
    *,
    group: str = "default",
    trace_id: str | None = None,
) -> StagingTicket:
    """Parse only the Gateway-issued staging ticket."""
    result = await gateway.execute(
        token,
        RESERVE_UPLOAD,
        {"group": group, "file": declaration},
        trace_id=trace_id,
    )
    ticket = require_mapping(result["requestStagingUpload"], "upload")
    headers: dict[str, str] = {}
    for pair in require_sequence(ticket["headers"], "headers"):
        field = require_mapping(pair, "signed header")
        key = field["name"]
        value = field["value"]
        assert isinstance(key, str) and isinstance(value, str)
        assert key in ("content-type", "if-none-match") or key.startswith(
            "x-amz-"
        )
        assert key not in headers
        headers[key] = value
    url = ticket["uploadUrl"]
    staging = ticket["stagingKey"]
    assert isinstance(url, str) and isinstance(staging, str)
    assert headers.get("if-none-match") == "*"
    return StagingTicket(staging, url, headers)


async def stage_upload(
    gateway: GatewayClient,
    token: str,
    content: bytes,
    name: str,
    *,
    group: str = "default",
    mime: str = "text/plain",
    trace_id: str | None = None,
) -> str:
    """Stage a single file through the normal direct transfer protocol."""
    ticket = await reserve_upload(
        gateway,
        token,
        upload_declaration(content, name, mime),
        group=group,
        trace_id=trace_id,
    )
    assert await ticket.put(content) in (200, 201, 204)
    return ticket.key


class _FixtureStorage(TypedDict):
    endpoint_url: str
    aws_access_key_id: str
    aws_secret_access_key: str
    region_name: str


_FIXTURE_STORAGE: _FixtureStorage = {
    "endpoint_url": "http://127.0.0.1:19000",
    "aws_access_key_id": "minioadmin",
    "aws_secret_access_key": "minioadmin",
    "region_name": "us-east-1",
}


@asynccontextmanager
async def foreign_object_copy(source: str) -> AsyncGenerator[str, None]:
    """Copy real delegation metadata across scopes only in the isolated bucket."""
    if not source.startswith(f"{TENANT_ID}/raw/default/"):
        raise ValueError("Unexpected fixture source")
    foreign = source.replace(TENANT_ID, "isolated_e2e_tenant", 1)
    async with aioboto3.Session().client("s3", **_FIXTURE_STORAGE) as client:
        await client.copy_object(
            Bucket="lake",
            Key=foreign,
            CopySource={"Bucket": "lake", "Key": source},
            MetadataDirective="COPY",
        )
        try:
            yield foreign
        finally:
            await client.delete_object(Bucket="lake", Key=foreign)


async def read_s3_object(key: str) -> S3ObjectEvidence | None:
    """Reads final metadata and tags from the test bucket, if present."""
    session = aioboto3.Session()
    try:
        async with session.client("s3", **_FIXTURE_STORAGE) as client:
            head = await client.head_object(Bucket="lake", Key=key)
            tagging = await client.get_object_tagging(Bucket="lake", Key=key)
    except ClientError as error:
        status = error.response.get("ResponseMetadata", {}).get(
            "HTTPStatusCode"
        )
        if status == 404:
            return None
        raise
    return S3ObjectEvidence(
        metadata=head.get("Metadata", {}),
        tags={item["Key"]: item["Value"] for item in tagging.get("TagSet", [])},
        etag=_optional_text(head, "ETag"),
    )


async def _run_kafka_consumer[T](consume: Callable[[Event], T]) -> T:
    """Keep the worker's consumer alive until it has closed on its own thread."""
    stopped = Event()
    worker = asyncio.create_task(asyncio.to_thread(consume, stopped))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        stopped.set()
        completion = asyncio.gather(worker, return_exceptions=True)
        while not completion.done():
            try:
                await asyncio.shield(completion)
            except asyncio.CancelledError:
                continue
        raise


def _consume_dead_letter(stopped: Event) -> StepResult:
    """Reads one real terminal event for the isolated lifecycle's failed upload."""
    consumer = Consumer(
        {
            "bootstrap.servers": "127.0.0.1:19092",
            "group.id": f"galadril-e2e-failure-{uuid4()}",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    deadline = time.monotonic() + 60.0
    try:
        consumer.subscribe(["pipeline.dead-letter.v1"])
        while (
            not stopped.is_set()
            and (remaining := deadline - time.monotonic()) > 0
        ):
            message = consumer.poll(min(_KAFKA_POLL_SECONDS, remaining))
            if message is None or message.error() is not None:
                continue
            payload = message.value()
            if isinstance(payload, bytes):
                result = StepResult.model_validate_json(payload)
                if (
                    result.tenant_id == TENANT_ID
                    and f"/{PIPELINE_ID}/" in result.pipeline
                ):
                    return result
    finally:
        consumer.close()
    raise AssertionError("The pipeline did not publish its terminal failure")


async def consume_dead_letter() -> StepResult:
    """Read the isolated tenant's terminal event and close on cancellation."""
    return await _run_kafka_consumer(_consume_dead_letter)


class _KafkaOffsetProbe(Protocol):
    def get_watermark_offsets(
        self, partition: TopicPartition, timeout: float
    ) -> tuple[int, int] | None: ...


_STREAMING_COMMAND_TOPICS = (
    "pipeline.commands.cpu.v1",
    "pipeline.commands.gpu.v1",
    "pipeline.commands.causal.v1",
)


def require_empty_streaming_command_topics(consumer: _KafkaOffsetProbe) -> None:
    """Require pristine isolated command topics before releasing a publication."""
    for topic in _STREAMING_COMMAND_TOPICS:
        bounds = consumer.get_watermark_offsets(TopicPartition(topic, 0), 3.0)
        if bounds != (0, 0):
            raise AssertionError(
                f"Expected an empty command partition before publication: {topic}"
            )


async def assert_no_streaming_commands() -> None:
    """Read the real command watermarks without joining a worker consumer group."""

    def inspect_topics() -> None:
        consumer = Consumer(
            {
                "bootstrap.servers": "127.0.0.1:19092",
                "group.id": f"galadril-e2e-unpublished-{uuid4()}",
                "enable.auto.commit": False,
                "allow.auto.create.topics": False,
            }
        )
        try:
            require_empty_streaming_command_topics(consumer)
        finally:
            consumer.close()

    await asyncio.to_thread(inspect_topics)


def cpu_topic_offsets(
    consumer: _KafkaOffsetProbe,
) -> dict[str, tuple[int, int] | None]:
    """Returns Kafka end-to-end fixture offsets without reading record contents."""
    offsets: dict[str, tuple[int, int] | None] = {}
    for topic in (
        "s3-notification",
        "e2e.raw",
        "pipeline.commands.gpu.v1",
        "pipeline.results.v1",
        "pipeline.lineage.v1",
    ):
        try:
            offsets[topic] = consumer.get_watermark_offsets(
                TopicPartition(topic, 0), 1.0
            )
        except KafkaException:
            offsets[topic] = None
    return offsets


def cpu_notification_matches(payload: bytes, source_key: str) -> bool:
    """Identifies the isolated lake object without returning its data or name."""
    try:
        notification = _JSON.validate_json(payload)
    except ValidationError:
        return False
    if not is_json_object(notification):
        return False
    for record in iter_json_objects(notification.get("Records")):
        event = record.get("eventName")
        location = record.get("s3")
        if (
            not isinstance(event, str)
            or not event.startswith("s3:ObjectCreated:")
            or not is_json_object(location)
        ):
            continue
        bucket = location.get("bucket")
        obj = location.get("object")
        if (
            is_json_object(bucket)
            and bucket.get("name") == "lake"
            and is_json_object(obj)
            and isinstance(key := obj.get("key"), str)
            and unquote(key) == source_key
        ):
            return True
    return False


def _notification_offset(
    consumer: Consumer,
    offsets: tuple[int, int] | None,
    source_key: str,
    stopped: Event,
) -> int | None:
    """Return an exact offset, -1 for proven absence or None for uncertainty."""
    if offsets is None:
        return None
    low, high = offsets
    if low == high:
        return -1
    first = max(low, high - 64)
    deadline = time.monotonic() + 3.0
    consumer.assign([TopicPartition("s3-notification", 0, first)])
    while (
        not stopped.is_set() and (remaining := deadline - time.monotonic()) > 0
    ):
        message = consumer.poll(min(_KAFKA_POLL_SECONDS, remaining))
        if message is None or message.error() is not None:
            continue
        offset = message.offset()
        if type(offset) is not int:
            continue
        body = message.value()
        if (
            offset < high
            and isinstance(body, bytes)
            and cpu_notification_matches(body, source_key)
        ):
            return offset
        if offset >= high - 1:
            return -1 if first == low else None
    return None


async def notification_boundary(
    source_key: str, previous: CpuIngressEvidence | None
) -> int:
    """Prove a notification exists and output stayed at its initial or prior offset."""
    raw = previous.raw_offset + 1 if previous else 0
    command = previous.command_offset + 1 if previous else 0

    def inspect(stopped: Event) -> int:
        consumer = Consumer(
            {
                "bootstrap.servers": "127.0.0.1:19092",
                "group.id": f"galadril-e2e-boundary-{uuid4()}",
                "enable.auto.commit": False,
                "allow.auto.create.topics": False,
            }
        )
        try:
            offsets = cpu_topic_offsets(consumer)
            window = offsets["s3-notification"]
            offset = _notification_offset(consumer, window, source_key, stopped)
            if offset is None or offset < 0:
                raise LookupError("Missing test notification")
            if offsets["e2e.raw"] != (0, raw) or offsets[
                "pipeline.commands.gpu.v1"
            ] != (0, command):
                raise AssertionError(
                    "Unexpected delivery after isolation check"
                )
            return offset + 1
        finally:
            consumer.close()

    return await _run_kafka_consumer(inspect)


def _consume_cpu_result(
    offset: int,
    pipeline: str,
    source_key: str,
    step: str,
    stopped: Event,
    tenant: str,
) -> tuple[int, StepResult]:
    consumer = Consumer(
        {
            "bootstrap.servers": "127.0.0.1:19092",
            "group.id": f"galadril-e2e-cpu-output-{uuid4()}",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "allow.auto.create.topics": False,
        }
    )
    deadline = time.monotonic() + 120.0
    try:
        # The CPU fixture provisions a dedicated single-partition result topic.
        consumer.assign([TopicPartition("pipeline.results.v1", 0, offset)])
        while (
            not stopped.is_set()
            and (remaining := deadline - time.monotonic()) > 0
        ):
            message = consumer.poll(min(_KAFKA_POLL_SECONDS, remaining))
            if message is None or message.error() is not None:
                continue
            body = message.value()
            position = message.offset()
            if not isinstance(body, bytes) or type(position) is not int:
                raise PipelineExecutionError(
                    "CPU fixture received an invalid Kafka result"
                )
            result = StepResult.model_validate_json(body)
            if (
                result.tenant_id != tenant
                or result.pipeline != pipeline
                or result.step != step
            ):
                raise PipelineExecutionError(
                    "Unexpected CPU fixture publication"
                )
            return position + 1, result
        error = PipelineExecutionError(
            f"CPU fixture did not publish its {step} result"
        )
        if not stopped.is_set():
            offsets = cpu_topic_offsets(consumer)
            error.add_note(f"CPU fixture Kafka watermarks: {offsets}")
            try:
                position = _notification_offset(
                    consumer,
                    offsets.get("s3-notification"),
                    source_key,
                    stopped,
                )
                observed = position >= 0 if position is not None else None
            except KafkaException:
                observed = None
            error.add_note(
                f"CPU fixture promotion notification observed: {observed}"
            )
        raise error
    finally:
        consumer.close()


async def consume_cpu_result(
    offset: int,
    pipeline: str,
    source_key: str,
    *,
    step: str = "infer",
    tenant: str = TENANT_ID,
) -> tuple[int, StepResult]:
    """Starts at the exact next offset without waiting for a group rebalance."""
    return await _run_kafka_consumer(
        lambda stopped: _consume_cpu_result(
            offset, pipeline, source_key, step, stopped, tenant
        )
    )


@dataclass(frozen=True, slots=True)
class CpuIngressEvidence:
    """Broker evidence and a private trace join key for a promoted object."""

    notification_offset: int
    raw_schema_id: int
    raw_offset: int
    command_offset: int
    broker_ms: int
    traceparent: str = field(default="", compare=False, repr=False)


def require_cpu_ingress_command(
    command: PipelineCommand, pipeline: str, source_key: str
) -> None:
    """Requires the durable GOL handoff on the exact released Kafka command."""
    source = command.payload.get("record")
    if (
        command.tenant_id != TENANT_ID
        or command.pipeline != pipeline
        or command.step != "infer"
        or command.step_type is not StepType.INFERENCE
        or command.resource_class is not ResourceClass.GPU
        or command.admission is not None
        or command.lineage is None
        or not is_json_object(source)
        or source.get("storage_path") != f"s3://lake/{source_key}"
    ):
        raise PipelineExecutionError(
            "Vision command lost its released source or publication"
        )


@dataclass(frozen=True, slots=True)
class _TextObservation:
    source: UUID
    content: bytes = field(repr=False)

    @property
    def key(self) -> str:
        return str(uuid5(NAMESPACE_URL, f"observation:{self.source}:0"))

    def verify(self, command: PipelineCommand) -> str:
        """Check the released identity, lineage, bytes and absence of live grants."""
        record = require_mapping(command.payload.get("record"), "record")
        raw = require_mapping(record.get("raw_payload"), "raw payload")
        evidence = require_mapping(record.get("payload_ref"), "evidence")
        authz = require_mapping(raw.get("authz"), "authorization")
        lineage = require_mapping(record.get("lineage"), "lineage")
        parent = lineage.get("traceparent")
        if (
            not isinstance(parent, str)
            or not re.fullmatch("00-[a-f0-9]{32}-[a-f0-9]{16}-01", parent)
            or parent[3:35] == "0" * 32
            or parent[36:52] == "0" * 16
            or record.get("record_id") != self.key
            or record.get("tenant_id") != TENANT_ID
            or record.get("source") != "e2e_text"
            or lineage.get("idempotency_key") != self.key
            or lineage.get("correlation_id") != str(self.source)
            or raw.get("content") != self.content.decode("utf-8")
            or "gol_admission" in authz
            or evidence.get("hash_algorithm") != "SHA256"
            or evidence.get("content_hash")
            != hashlib.sha256(self.content).hexdigest()
            or evidence.get("size_bytes") != len(self.content)
        ):
            raise PipelineExecutionError("Vision changed the observation")
        return parent


def require_bronze_frame(
    pipeline: str,
    expected_key: bytes,
    key: bytes | None,
    payload: bytes,
    headers: Sequence[tuple[str, str | bytes | None]]
    | Mapping[str, str | bytes | None]
    | None,
) -> int:
    """Check raw bytes independently of Vision's MAC and full Avro verification."""
    tenant, pipeline_id, revision = pipeline.split("/")
    expected = {
        "galadril-tenant-id": tenant.encode(),
        "galadril-pipeline-id": pipeline_id.encode(),
        "galadril-pipeline-revision": revision.encode(),
        "ce_specversion": b"1.0",
        "ce_id": expected_key,
        "ce_source": b"urn:galadril:intake",
        "ce_type": b"io.galadril.ingestion.observation.v1",
        "content-type": b"application/avro",
    }
    if isinstance(headers, Mapping):
        raise PipelineExecutionError("Coalesced headers lose multiplicity")
    seen: dict[str, bytes] = {}
    for name, value in headers or ():
        lower = name.lower()
        if lower in ("traceparent", "tracestate"):
            continue
        if lower in seen or not isinstance(value, bytes) or name != lower:
            raise PipelineExecutionError("Ambiguous Bronze header")
        seen[lower] = value
    tag = seen.pop("galadril-ingestion-mac", b"")
    if len(tag) != 32 or seen != expected or key != expected_key:
        raise PipelineExecutionError("Incorrect Bronze identity or headers")
    schema_id = int.from_bytes(payload[1:5], "big")
    if not 5 < len(payload) <= 960 * 1024 or payload[0] != 0 or not schema_id:
        raise PipelineExecutionError("Intake did not publish framed Avro")
    return schema_id


def _consume_cpu_ingress(
    pipeline: str,
    source_key: str,
    observation: _TextObservation,
    previous: CpuIngressEvidence | None,
    stopped: Event,
) -> CpuIngressEvidence:
    consumer = Consumer(
        {
            "bootstrap.servers": "127.0.0.1:19092",
            "group.id": f"galadril-e2e-ingress-observe-{uuid4()}",
            "enable.auto.commit": False,
            "allow.auto.create.topics": False,
        }
    )
    notification_offset: int | None = None
    raw_schema_id: int | None = None
    parents: list[str | bytes | None] = []
    lineage_parent = ""
    raw_offset: int | None = None
    notification_ms: int | None = None
    raw_ms: int | None = None
    command_offset: int | None = None
    deadline = time.monotonic() + 120.0
    try:
        consumer.assign(
            [
                TopicPartition(
                    "s3-notification",
                    0,
                    previous.notification_offset + 1 if previous else 0,
                ),
                TopicPartition(
                    "e2e.raw", 0, previous.raw_offset + 1 if previous else 0
                ),
                TopicPartition(
                    "pipeline.commands.gpu.v1",
                    0,
                    previous.command_offset + 1 if previous else 0,
                ),
            ]
        )
        while (
            not stopped.is_set()
            and (remaining := deadline - time.monotonic()) > 0
        ):
            record = consumer.poll(min(_KAFKA_POLL_SECONDS, remaining))
            if record is None or record.error() is not None:
                continue
            payload = record.value()
            offset = record.offset()
            if not isinstance(payload, bytes) or type(offset) is not int:
                continue
            match record.topic():
                case "s3-notification":
                    if cpu_notification_matches(payload, source_key):
                        notification_offset = offset
                        notification_ms = record.timestamp()[1]
                case "e2e.raw":
                    headers = record.headers()
                    raw_schema_id = require_bronze_frame(
                        pipeline,
                        observation.key.encode("ascii"),
                        record.key(),
                        payload,
                        headers,
                    )
                    if isinstance(headers, list):
                        parents = [
                            value
                            for name, value in headers
                            if name.lower() == "traceparent"
                        ]
                    raw_offset = offset
                    raw_ms = record.timestamp()[1]
                case "pipeline.commands.gpu.v1":
                    command = PipelineCommand.model_validate_json(payload)
                    require_cpu_ingress_command(command, pipeline, source_key)
                    lineage_parent = observation.verify(command)
                    command_offset = offset
                case _:
                    raise PipelineExecutionError(
                        "Unexpected broker topic in the Intake proof"
                    )
            if (
                notification_offset is not None
                and raw_offset is not None
                and raw_schema_id is not None
                and command_offset is not None
            ):
                if (
                    type(notification_ms) is not int
                    or type(raw_ms) is not int
                    or notification_ms <= 0
                    or raw_ms <= 0
                ):
                    raise PipelineExecutionError("Missing Kafka timestamps")
                if parents != [lineage_parent.encode("ascii")]:
                    raise PipelineExecutionError("Broken Bronze trace context")
                return CpuIngressEvidence(
                    notification_offset,
                    raw_schema_id,
                    raw_offset,
                    command_offset,
                    raw_ms - notification_ms,
                    lineage_parent,
                )
        raise PipelineExecutionError(
            f"Incomplete CPU ingress proof: notification_offset={notification_offset}, "
            f"raw_schema_id={raw_schema_id}, command_offset={command_offset}"
        )
    finally:
        consumer.close()


async def consume_cpu_ingress(
    pipeline: str,
    source_key: str,
    content: bytes,
    *,
    previous: CpuIngressEvidence | None = None,
) -> CpuIngressEvidence:
    """Reconstruct the text observation key from trusted object coordinates."""
    stored = await read_s3_object(source_key)
    if not stored or not stored.etag:
        raise PipelineExecutionError("Promoted S3 object lacks an ETag")
    validator = stored.etag.strip('"')
    source = uuid5(
        NAMESPACE_URL, f"source-object:s3://lake/{source_key}#{validator}"
    )
    observation = _TextObservation(source, content)
    return await _run_kafka_consumer(
        lambda stopped: _consume_cpu_ingress(
            pipeline, source_key, observation, previous, stopped
        )
    )


def _consume_lineage(
    expected_statuses: Mapping[str, frozenset[str]],
    correlation_id: str,
    timeout_seconds: float,
    stopped: Event,
    tenant: str,
) -> list[dict[str, object]]:
    """Consumes one correlated lineage chain from its production Kafka topic."""
    consumer = Consumer(
        {
            "bootstrap.servers": "127.0.0.1:19092",
            "group.id": f"galadril-e2e-assert-{uuid4()}",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    events: list[dict[str, object]] = []
    observed: dict[str, set[str]] = {}
    deadline = time.monotonic() + timeout_seconds
    try:
        consumer.subscribe(["pipeline.lineage.v1"])
        while (
            not stopped.is_set()
            and (remaining := deadline - time.monotonic()) > 0
            and not lineage_statuses_complete(observed, expected_statuses)
        ):
            message = consumer.poll(min(_KAFKA_POLL_SECONDS, remaining))
            if message is None or message.error() is not None:
                continue
            value = message.value()
            if not isinstance(value, bytes):
                continue
            decoded = _JSON.validate_json(value)
            if not isinstance(decoded, dict):
                continue
            event = require_mapping(decoded, "lineage event")
            if event.get("tenant_id") != tenant:
                continue
            if event.get("correlation_id") != correlation_id:
                continue
            pipeline = event.get("pipeline")
            if (
                not isinstance(pipeline, str)
                or f"/{PIPELINE_ID}/" not in pipeline
            ):
                continue
            events.append(event)
            step = event.get("step")
            status = event.get("status")
            if isinstance(step, str) and isinstance(status, str):
                observed.setdefault(step, set()).add(status)
    finally:
        consumer.close()
    if not lineage_statuses_complete(observed, expected_statuses):
        missing = {
            step: sorted(statuses - observed.get(step, set()))
            for step, statuses in expected_statuses.items()
            if not statuses.issubset(observed.get(step, set()))
        }
        raise AssertionError(
            f"Missing lineage statuses for {correlation_id}: {missing}"
        )
    return events


async def consume_lineage(
    expected_statuses: Mapping[str, frozenset[str]],
    correlation_id: str,
    timeout_seconds: float,
    *,
    tenant: str = TENANT_ID,
) -> list[dict[str, object]]:
    """Consume only the scoped lineage and close the consumer on cancellation."""
    return await _run_kafka_consumer(
        lambda stopped: _consume_lineage(
            expected_statuses, correlation_id, timeout_seconds, stopped, tenant
        )
    )


def lineage_statuses_complete(
    observed: Mapping[str, set[str]],
    required: Mapping[str, frozenset[str]],
) -> bool:
    """Requires every transition before stopping a cross-partition read."""
    return all(
        statuses.issubset(observed.get(step, set()))
        for step, statuses in required.items()
    )


async def read_tempo_trace(trace_id: str) -> dict[str, object] | None:
    """Returns one Tempo trace after it becomes queryable."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"http://127.0.0.1:13200/api/traces/{trace_id}"
        )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    body = _JSON.validate_json(response.content)
    return require_mapping(body, "Tempo trace")


@asynccontextmanager
async def capture_tempo_failure(trace_id: str) -> AsyncGenerator[None, None]:
    """Adds bounded error spans while the test's collector is still running."""
    try:
        yield
    except Exception as error:

        async def error_spans() -> tuple[str, ...] | None:
            trace = await read_tempo_trace(trace_id)
            return (
                tempo_error_spans(trace) if trace is not None else ()
            ) or None

        try:
            names = await eventually(
                error_spans, timeout_seconds=15, description="Tempo error spans"
            )
        except AssertionError:
            error.add_note(
                f"No error spans exported for Tempo trace {trace_id}"
            )
        else:
            error.add_note(
                f"Tempo trace {trace_id} error spans: {', '.join(names)}"
            )
        raise


def statuses_by_step(
    events: Sequence[Mapping[str, object]],
) -> dict[str, set[str]]:
    """Groups lineage statuses by pipeline step for compact assertions."""
    statuses: dict[str, set[str]] = {}
    for event in events:
        step = event.get("step")
        status = event.get("status")
        if isinstance(step, str) and isinstance(status, str):
            statuses.setdefault(step, set()).add(status)
    return statuses
