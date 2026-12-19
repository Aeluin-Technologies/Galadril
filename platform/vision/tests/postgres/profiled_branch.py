"""One real Vision indexing branch with isolated model and GOL transports."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from galadril_model_client import ModelClient
from galadril_ontology import (
    GolBlockContract,
    GolEffect,
    GolLease,
    GolRequest,
    GolRuntimeManager,
)
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_DEADLINE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from galadril_pipeline.capabilities import builtin_catalog
from galadril_pipeline.config import StepType
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_vision.adapters.builtin import (
    BuiltinStepAdapter,
    builtin_validator,
)
from galadril_vision.adapters.entity_embedding import EntityEmbeddingStep
from galadril_vision.adapters.logical_model import LogicalModelStep
from galadril_vision.application.execution import execute_bound_step
from galadril_vision.common.config import PostgresConnectorConfig, VisionConfig
from galadril_vision.common.exceptions import VectorSearchError
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.vector import VectorStore
from pydantic import JsonValue, TypeAdapter
from vision_scribe_fixtures import broker, local_plan
from vision_sink_fixtures import SinkPermitGateway, claim_sink

_REVISION = "e" * 32
_PIPELINE = f"tenant-a/profiled/{_REVISION}"
_ADMISSION = "sink-admission"
_VECTOR = [0.0, 1.0] + [0.0] * 1022
_JSON = TypeAdapter(dict[str, JsonValue])


class _BranchGateway(SinkPermitGateway):
    """Match the transfer and capture the exact observation allowed for storage."""

    def __init__(self, profile: EmbeddingProfile) -> None:
        self.profile = profile
        self.transferring = False
        self.writes: list[GolEffect] = []
        self.vector = _VECTOR

    @asynccontextmanager
    async def protected_remote(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
        remote_effect: RemoteEffect,
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert admission == _ADMISSION
        assert request.tenant_id == selected.tenant_id == "tenant-a"
        assert (
            request.pipeline_revision_id == _REVISION
            and request.block_id == "index"
        )
        assert request.source_object_id == "raw:tenant-a/raw/profile.txt"
        (transfer,) = effects
        assert transfer == GolEffect(
            operation="transfer",
            target="operations::Observation",
            destination="llm",
            purpose="extraction",
            embeddingSpaceId=self.profile.space_id,
        )
        self.transferring = True
        try:
            yield (self.profile.model_dump_json(),)
            assert remote_effect.settled
        finally:
            self.transferring = False

    def embed(self, request: httpx.Request) -> httpx.Response:
        """Respond only while the matching transfer remains open."""
        body = _JSON.validate_json(request.content)
        assert body["tenant"] == "tenant-a"
        assert body["slot"] == "entity.embedding"
        if request.url.path == "/internal/models/resolve":
            assert not self.transferring and "input" not in body
            return httpx.Response(
                200, json=local_plan(self.profile, "tenant-a")
            )
        assert self.transferring and request.headers[EFFECT_DEADLINE_HEADER]
        assert request.url.path == "/internal/models/execute"
        assert body["input"] == {
            "images": [],
            "texts": ["profiled observation"],
            "query": False,
            "purpose": "entity",
            "execution_id": self.profile.index.execution_id,
        }
        return httpx.Response(
            200,
            headers={
                EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]
            },
            json={
                "execution": body["execution"],
                "output": {
                    "profile_id": self.profile.index.execution_id,
                    "encoder": self.profile.index.model_dump(mode="json"),
                    "vectors": [self.vector],
                },
            },
        )

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert (
            request.tenant_id == selected.tenant_id and admission == _ADMISSION
        )
        if request.block_id == "read":
            (read,) = effects
            assert (
                read.operation == "read" and read.target == "operations::State"
            )
            yield (None,)
            return
        assert request.block_id == "sink"
        async with super().protected(
            request, selected, admission, effects=effects
        ) as receipts:
            *_, write = effects
            assert (
                write.operation == "write"
                and write.target == "operations::Embedding"
            )
            assert (
                write.destination == "eskg" and write.purpose == "persistence"
            )
            value = write.proposal
            assert value is not None
            assert (
                value["tenant_id"] == "tenant-a" and value["modality"] == "text"
            )
            assert value["embedding_profile"] == self.profile.space_id
            assert (
                value["embedding_execution_id"]
                == self.profile.index.execution_id
            )
            if self.profile.index.artifact_sha256 is not None:
                assert (
                    value["embedding_artifact_sha256"]
                    == self.profile.index.artifact_sha256
                )
                assert "embedding_remote_identity_sha256" not in value
            else:
                assert (
                    value["embedding_remote_identity_sha256"]
                    == self.profile.index.remote_identity_sha256
                )
                assert "embedding_artifact_sha256" not in value
            assert value["model_name"] == self.profile.index.model
            assert value["model_version"] == self.profile.index.revision
            assert value["embedding"] == self.vector
            self.writes.append(write)
            yield tuple(
                f"{value}-attempt-{len(self.writes)}" for value in receipts
            )


def _publication(
    postgres: PostgresConnectorConfig,
    profile: EmbeddingProfile,
    *,
    logical: bool = False,
) -> VisionConfig:
    (capability,) = (
        item
        for item in builtin_catalog().capabilities
        if item.id == "core.model.entity_embedding"
    )
    assert capability.model_class == EntityEmbeddingStep.MODEL
    assert capability.step_type == "inference"
    params = {
        "gol_transfer_symbol_key": "operations::Observation",
        "embedding_space_id": profile.space_id,
    }
    builtin_validator(capability.parameters_schema).validate(params)
    return VisionConfig.model_validate(
        {
            "connectors": {
                "postgres": postgres,
                "kafka": {
                    "brokers": ["kafka:9092"],
                    "schema_registry": "http://registry:8081",
                    "consumer_group": "profiled",
                },
                "s3": {
                    "endpoint": "http://storage:9000",
                    "access_key": "fixture",
                    "secret_key": "fixture",
                    "region": "us-east-1",
                    "bucket": "raw",
                },
                "spicedb": {"endpoint": "spicedb:50051", "token": "fixture"},
                "scribe_endpoint": "http://scribe:8090",
            },
            "name": _PIPELINE,
            "runtime_pipeline_id": "profiled",
            "runtime_revision_id": _REVISION,
            "runtime_tenant_id": "tenant-a",
            "identity_resolution": {"enabled": True},
            "sources": [
                {
                    "id": "source",
                    "topic": "raw",
                    "match_pattern": ".*",
                    "schema_path": "record.avsc",
                }
            ],
            "pipeline": [
                {
                    "step": "index",
                    "input_from": ["source"],
                    "type": capability.step_type,
                    "ontology_required": True,
                    **(
                        {
                            "model_requirement": {
                                "slot": "entity.embedding",
                                "capability": "embedding",
                            },
                            "params": {
                                "gol_transfer_symbol_key": "operations::Observation"
                            },
                        }
                        if logical
                        else {
                            "capability_id": capability.id,
                            "capability_version": capability.plugin_version,
                            "model": capability.model_class,
                            "params": params,
                        }
                    ),
                },
                {
                    "step": "resolve",
                    "input_from": ["index"],
                    "type": "resolve",
                    "ontology_required": True,
                    "params": {
                        "gol_state_symbol_key": "operations::State",
                        "modality": "text",
                    },
                },
                {
                    "step": "sink",
                    "input_from": ["resolve"],
                    "type": "sink",
                    "ontology_required": True,
                    "params": {
                        "gol_symbol_key": "operations::Person",
                        "gol_event_symbol_key": "operations::Observation",
                        "gol_entity_state_symbol_key": "operations::State",
                        "gol_edge_symbol_key": "operations::Observed",
                        "gol_embedding_symbol_key": "operations::Embedding",
                        "modality": "text",
                    },
                },
            ],
        }
    )


async def _deliver(
    client: PostgresClient,
    config: VisionConfig,
    manager: GolRuntimeManager,
    indexer: EntityEmbeddingStep | LogicalModelStep,
    builtin: BuiltinStepAdapter,
    *,
    changed_state: bool = False,
) -> None:
    payload: dict[str, JsonValue] = {
        "record": {
            "record_id": "profiled-branch",
            "source": "fixture",
            "timestamp": "2026-10-05T00:00:00Z",
            "storage_path": "s3://raw/tenant-a/raw/profile.txt",
            "raw_payload": {
                "content": "profiled observation",
                "metadata": {"embedding_profile": "untrusted"},
                "authz": {
                    "requested_resource": "raw:tenant-a/raw/profile.txt",
                    "tuples": [
                        {
                            "resource": "raw:tenant-a/raw/profile.txt",
                            "relation": "reader",
                            "subject": "user:fixture-reader",
                        }
                    ],
                },
            },
        }
    }
    correlation = uuid4()
    for step in config.to_pipeline_config().pipeline:
        if changed_state and step.type is StepType.SINK:
            data = payload["data"]
            assert isinstance(data, list)
            (row,) = data
            assert isinstance(row, dict)
            row["confidence"] = 0.75
        command = PipelineCommand(
            correlation_id=correlation,
            tenant_id="tenant-a",
            pipeline=_PIPELINE,
            step=step.step,
            step_type=step.type,
            resource_class=ResourceClass.CPU,
            admission=_ADMISSION,
            payload=payload,
        )
        fence = None
        if step.type is StepType.SINK:
            fence = await claim_sink(
                client,
                tenant_id="tenant-a",
                pipeline=_PIPELINE,
                revision=_REVISION,
                admission=_ADMISSION,
                command_id=command.event_id,
            )
        payload = await execute_bound_step(
            command,
            step=step,
            ontology=manager,
            pipeline_id="profiled",
            revision_id=_REVISION,
            invoke=indexer.execute
            if step.type is StepType.INFERENCE
            else partial(builtin.execute, execution_fence=fence),
        )
    assert payload["data"] == {"persisted": True}


async def check_profiled_branch(
    client: PostgresClient, postgres: PostgresConnectorConfig
) -> None:
    """Replay the same source and verify the receipt, tenant and query compatibility."""
    golden = EmbeddingProfile.model_validate_json(
        Path(
            "platform/pipeline/tests/fixtures/embedding_profile.json"
        ).read_bytes()
    )
    profile = EmbeddingProfile.create(
        query=golden.query, index=golden.index, dimension=1024, metric="l2"
    )
    config = _publication(postgres, profile)
    transport = _BranchGateway(profile)
    manager = GolRuntimeManager(transport)
    builtin = BuiltinStepAdapter(config)
    with broker(transport.embed):
        indexer = EntityEmbeddingStep(config)
        try:
            for _ in range(2):
                await _deliver(client, config, manager, indexer, builtin)
            with pytest.raises(VectorSearchError, match="replay conflict"):
                await _deliver(
                    client,
                    config,
                    manager,
                    indexer,
                    builtin,
                    changed_state=True,
                )
            transport.vector = [1.0] + [0.0] * 1023
            with pytest.raises(VectorSearchError, match="replay conflict"):
                await _deliver(client, config, manager, indexer, builtin)
        finally:
            await builtin.close()
            await indexer.close()

    second_config = _publication(postgres, golden)
    second_transport = _BranchGateway(golden)
    second_transport.vector = [1.0] + [0.0] * 1023
    second_builtin = BuiltinStepAdapter(second_config)
    with broker(second_transport.embed):
        second_indexer = EntityEmbeddingStep(second_config)
        try:
            await _deliver(
                client,
                second_config,
                GolRuntimeManager(second_transport),
                second_indexer,
                second_builtin,
            )
        finally:
            await second_builtin.close()
            await second_indexer.close()
    (second,) = second_transport.writes
    first, replay, changed_state, changed_vector = transport.writes
    assert first == changed_state and first != changed_vector
    assert first == replay and first.proposal is not None
    entity = first.proposal["entity_id"]
    assert isinstance(entity, str) and entity
    assert second.proposal is not None
    assert second.instance_id != first.instance_id
    assert second.proposal["entity_id"] == entity
    assert second.proposal["event_id"] == first.proposal["event_id"]
    async with client.tenant_connection("tenant-a") as connection:
        cursor = await connection.execute(
            """
            SELECT id, entity_id, embedding_profile, metadata->>'gol_receipt',metadata->'gol_value'
            FROM entity_embeddings WHERE entity_id=%s ORDER BY embedding_profile
        """,
            (entity,),
        )
        assert await cursor.fetchall() == sorted(
            [
                (
                    first.instance_id,
                    entity,
                    profile.space_id,
                    "sink-receipt-4-attempt-1",
                    first.proposal,
                ),
                (
                    second.instance_id,
                    entity,
                    golden.space_id,
                    "sink-receipt-4-attempt-1",
                    second.proposal,
                ),
            ],
            key=lambda row: row[2],
        )

        event = first.proposal["event_id"]
        assert isinstance(event, str)
        counts = await connection.execute(
            """
           SELECT (SELECT count(*) FROM eskg_events WHERE event_id=%s),
                  (SELECT count(*) FROM entity_states WHERE entity_id=%s AND event_id=%s),
                  (SELECT count(*) FROM identity_links WHERE entity_id=%s),
                  (SELECT count(*) FROM identity_prototypes WHERE entity_id=%s),
                  (SELECT count(*) FROM cypher('eskg_contract', $$
                      MATCH (a:Entity {id:$entity})-[r:APPEARS_IN]->(b:Event {id:$event})
                      WHERE a.tenant_id = 'tenant-a' AND b.tenant_id = 'tenant-a'
                      RETURN r
                  $$,%s::agtype) AS (r agtype))
        """,
            (
                event,
                entity,
                event,
                entity,
                entity,
                _JSON.dump_json({"entity": entity, "event": event}).decode(),
            ),
        )
        assert await counts.fetchone() == (1, 1, 0, 0, 1)
        state = await connection.execute(
            """
             SELECT state_value->>'gol_receipt',state_value->>'gol_state_receipt'
             FROM entity_states WHERE entity_id=%s AND event_id=%s
        """,
            (entity, event),
        )
        assert await state.fetchone() == (
            "sink-receipt-1-attempt-1",
            "sink-receipt-3-attempt-1",
        )

        grants = await connection.execute(
            """
            SELECT relationship.subject
            FROM authz_outbox AS outbox, LATERAL
                 jsonb_to_recordset(outbox.tuples_json)
                   AS relationship(resource text, relation text, subject text)
            WHERE outbox.object_id = 'profiled-branch'
              AND relationship.resource = %s AND relationship.relation = 'source'
            """,
            (f"entity_state:tenant-a/{entity}",),
        )
        assert await grants.fetchall() == [("raw:tenant-a/raw/profile.txt",)]

        # A stale revision and a mismatched authorization event both retain
        # the right dimension, space hash and execution hash.
        await connection.execute(
            """
            INSERT INTO entity_embeddings
                (tenant_id, id, entity_id, modality, embedding, created_at,
                 embedding_profile, metadata)
            SELECT tenant_id, suffix || id, entity_id, modality, embedding,
                   created_at, embedding_profile,
                   CASE WHEN suffix = 'revision'
                        THEN jsonb_set(metadata, '{gol_value,model_version}', '"stale"')
                        ELSE jsonb_set(metadata, '{event_id}', '"unrelated"') END
            FROM entity_embeddings CROSS JOIN (VALUES ('revision'), ('event')) AS bad(suffix)
            WHERE entity_id=%s AND embedding_profile=%s
            """,
            (entity, profile.space_id),
        )

    rebound = await _reindex(client, postgres, golden, entity)
    store = VectorStore(client, postgres)
    for tenant, space, expected in (
        ("tenant-a", profile, [(entity, 1.0)]),
        ("tenant-b", profile, []),
        ("tenant-a", golden, [(entity, 0.0)]),
        ("tenant-a", rebound, [(entity, 1.0)]),
        ("tenant-b", rebound, []),
    ):
        request = GolRequest(
            tenantId=tenant,
            pipelineId="profiled",
            pipelineRevisionId=_REVISION,
            blockId="read",
            sourceObjectId=f"raw:{tenant}/raw/profile.txt",
        )
        async with manager.bind(
            request,
            GolBlockContract(state_symbol_key="operations::State"),
            admission=_ADMISSION,
        ):
            assert await store.has_embeddings(
                tenant_id=tenant, profile=space, modality="text"
            ) is bool(expected)
            assert (
                await store.find_similar(
                    _VECTOR,
                    "text",
                    tenant,
                    profile=space,
                    query_encoder=space.query,
                )
                == expected
            )


def _remote_profile(version: str) -> EmbeddingProfile:
    encoder = Encoder.declare_remote(
        model="fixture/remote",
        revision=version,
        remote_identity_sha256=version * 64,
        modalities=("text",),
        preprocessing="text",
        tokenizer="remote",
        pooling="mean",
        normalization="l2",
        parameters={"dimensions": "1024"},
        instruction="",
    )
    return EmbeddingProfile.create(
        query=encoder, index=encoder, dimension=1024, metric="cosine"
    )


class _RebindingGateway(_BranchGateway):
    """Serve two immutable revisions to one unchanged logical publication."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = _JSON.validate_json(request.content)
        assert body["tenant"] == "tenant-a"
        assert body["slot"] == "entity.embedding"
        encoder = self.profile.index
        if request.url.path.endswith("/resolve"):
            assert "input" not in body
            route = {
                "execution": {
                    "tenant": "tenant-a",
                    "slot": "entity.embedding",
                    "capability": "embedding",
                    "model": encoder.model,
                    "adapter": "api",
                    "deployment": "api",
                    "revision": encoder.revision,
                    "profile_revision": encoder.revision * 32,
                    "provider": "vendor",
                    "remote_weights_unverified": True,
                    "execution_id": str(uuid4()),
                    "origin": "tenant_binding",
                    "contract_sha256": encoder.execution_id,
                },
                "target": {"kind": "remote"},
                "definition": {
                    "id": "remote",
                    "model": encoder.model,
                    "capabilities": ["embedding"],
                    "modalities": ["text"],
                    "input_schema": "text",
                    "output_schema": "vector",
                    "max_batch": 1,
                    "context": 4096,
                    "streaming": False,
                    "partition": "none",
                    "composition": "single",
                },
            }
            return httpx.Response(
                200,
                json={
                    **route,
                    "query": route,
                    "embedding_profile": self.profile.model_dump(mode="json"),
                },
            )
        assert self.transferring and request.headers[EFFECT_DEADLINE_HEADER]
        assert body["input"] == {
            "texts": ["profiled observation"],
            "query": False,
            "execution_id": encoder.execution_id,
            "purpose": "entity",
            "images": [],
        }
        return httpx.Response(
            200,
            headers={
                EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]
            },
            json={
                "execution": body["execution"],
                "output": {
                    "profile_id": encoder.execution_id,
                    "encoder": encoder.model_dump(mode="json"),
                    "vectors": [self.vector],
                },
            },
        )


async def _reindex(
    client: PostgresClient,
    postgres: PostgresConnectorConfig,
    previous: EmbeddingProfile,
    entity: str,
) -> EmbeddingProfile:
    """Replay the authorized source into a new space, preserving the previous rows."""
    config = _publication(postgres, previous, logical=True)
    first, second = _remote_profile("a"), _remote_profile("b")
    gateway = _RebindingGateway(first)
    manager = GolRuntimeManager(gateway)
    builtin = BuiltinStepAdapter(config)
    try:
        with TemporaryDirectory() as work:
            key = Path(work) / "key"
            key.write_bytes(bytes.fromhex("a" * 64))
            broker = ModelClient(
                "http://gateway", key, httpx.MockTransport(gateway.handle)
            )
            with patch.object(ModelClient, "configured", return_value=broker):
                for space in (first, second, second):
                    gateway.profile = space
                    gateway.vector = (
                        _VECTOR if space == second else [1.0] + [0.0] * 1023
                    )
                    await _deliver(
                        client, config, manager, LogicalModelStep(), builtin
                    )
    finally:
        await builtin.close()
    original, replacement, replay = gateway.writes
    assert original.instance_id != replacement.instance_id
    assert replacement == replay
    async with client.tenant_connection("tenant-a") as connection:
        cursor = await connection.execute(
            """
            SELECT embedding_profile, metadata->'gol_value'->>'embedding_remote_identity_sha256'
            FROM entity_embeddings WHERE entity_id=%s AND embedding_profile IN (%s,%s)
            ORDER BY embedding_profile
            """,
            (entity, first.space_id, second.space_id),
        )
        assert await cursor.fetchall() == sorted(
            (space.space_id, space.index.remote_identity_sha256)
            for space in (first, second)
        )
    return second
