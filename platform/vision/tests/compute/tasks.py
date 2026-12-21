"""Unit tests for asynchronous database pipelines, states, and graph drivers."""

import asyncio
import json
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager, nullcontext
from types import MappingProxyType
from typing import Literal, Never, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from galadril_ontology import (
    GolBlockContract,
    GolDenied,
    GolEffect,
    GolError,
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolSymbolKind,
    GolUnavailable,
    active_gol_source_object_id,
)
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.eskg import GolReference
from galadril_vision.common.exceptions import TenantIsolationError
from galadril_vision.common.types import (
    EntityEmbedding,
    EventRecord,
    GraphVertex,
)
from galadril_vision.compute.tasks import (
    PostgresRuntimeState,
    PostgresStores,
    get_pg_stores,
    resolve_entities_batch,
    sink_to_db_batch,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.graph import GraphStore
from galadril_vision.connectors.postgres.vector import (
    CandidateSnapshot,
    IdentityCandidate,
    VectorStore,
)
from galadril_vision.identity.contracts import (
    IdentityResolutionError,
    ResolutionDecision,
    ResolutionRequest,
    SpatialEvidence,
)
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from pydantic import JsonValue, TypeAdapter


def _postgres_config(
    *, min_connections: int = 1, max_connections: int = 2
) -> PostgresConnectorConfig:
    """Builds a valid connector configuration for compute tests."""
    return PostgresConnectorConfig(
        database="vision",
        host="localhost",
        user="vision",
        password="secret",
        min_connections=min_connections,
        max_connections=max_connections,
    )


class TestPostgresRuntimeState:
    """Verifies dataclass attribute initialization across client environments."""

    def test_slots_and_defaults(self) -> None:
        """Validates property slot arrays isolate runtime handles cleanly."""
        state = PostgresRuntimeState()
        assert state.stores is None
        assert state.init_lock is None


class TestTasksDatabasePipelines:
    """Systematically evaluates connections, identity lookups, and graph mutation pipelines."""

    @pytest.mark.anyio
    async def test_get_pg_stores_cached_return(self) -> None:
        """Ensures active database links return directly from internal state caches."""
        client = MagicMock(spec=PostgresClient)
        vector_store = MagicMock(spec=VectorStore)
        graph_store = MagicMock(spec=GraphStore)
        state = PostgresRuntimeState(
            stores=PostgresStores(client, vector_store, graph_store)
        )
        c, v, g = await get_pg_stores(_postgres_config(), state)
        assert c is client
        assert v is vector_store
        assert g is graph_store

    @pytest.mark.anyio
    async def test_get_pg_stores_initialization_flow(self) -> None:
        """Validates pool limits settings when initializing connection pools."""
        state = PostgresRuntimeState()
        cfg = _postgres_config(min_connections=0, max_connections=0)

        with (
            patch(
                "galadril_vision.compute.tasks.PostgresClient"
            ) as mock_client_cls,
            patch("galadril_vision.compute.tasks.VectorStore") as mock_v_cls,
            patch("galadril_vision.compute.tasks.GraphStore") as mock_g_cls,
        ):
            connect = AsyncMock()
            mock_client = AsyncMock(connect=connect)
            mock_client_cls.return_value = mock_client
            vector_store = MagicMock(spec=VectorStore)
            graph_store = MagicMock(spec=GraphStore)
            mock_v_cls.return_value = vector_store
            mock_g_cls.return_value = graph_store

            c, v, g = await get_pg_stores(cfg, state)
            assert c == mock_client
            assert v is vector_store
            assert g is graph_store
            mock_client_cls.assert_called_once_with(
                cfg.model_copy(
                    update={"min_connections": 1, "max_connections": 1}
                )
            )
            assert (cfg.min_connections, cfg.max_connections) == (0, 0)
            connect.assert_awaited_once_with(
                initialize_database_infrastructure=False
            )

    @pytest.mark.anyio
    async def test_get_pg_stores_exception_handling(self) -> None:
        """Verifies that pool setup errors reset state handles before propagating."""
        state = PostgresRuntimeState()
        with patch(
            "galadril_vision.compute.tasks.PostgresClient"
        ) as mock_client_cls:
            connect = AsyncMock(
                side_effect=RuntimeError("Pool connection refused")
            )
            mock_client = AsyncMock(connect=connect)
            mock_client_cls.return_value = mock_client

            with pytest.raises(RuntimeError, match="Pool connection refused"):
                await get_pg_stores(_postgres_config(), state)

            assert state.stores is None

    @pytest.mark.anyio
    async def test_rejected_store_composition_never_opens_a_pool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        opened = 0

        class Client:
            def __init__(self, _config: PostgresConnectorConfig) -> None:
                pass

            async def connect(
                self, *, initialize_database_infrastructure: bool
            ) -> None:
                nonlocal opened
                assert not initialize_database_infrastructure
                opened += 1

        def reject_graph(_client: object, _config: object) -> GraphStore:
            raise ValueError("fixture invalid graph")

        state = PostgresRuntimeState()
        config = _postgres_config()
        monkeypatch.setattr(
            "galadril_vision.compute.tasks.PostgresClient",
            Client,
        )
        with monkeypatch.context() as failing:
            failing.setattr(
                "galadril_vision.compute.tasks.GraphStore", reject_graph
            )
            with pytest.raises(ValueError, match="fixture invalid graph"):
                await get_pg_stores(config, state)

        assert opened == 0
        ready = await get_pg_stores(config, state)
        assert await get_pg_stores(config, state) is ready
        assert opened == 1

    @pytest.mark.anyio
    async def test_cancelling_store_waiter_does_not_replace_the_owner(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        opening = asyncio.Event()
        release = asyncio.Event()
        opened = 0

        class Client:
            def __init__(self, _config: PostgresConnectorConfig) -> None:
                pass

            async def connect(
                self, *, initialize_database_infrastructure: bool
            ) -> None:
                nonlocal opened
                assert not initialize_database_infrastructure
                opened += 1
                opening.set()
                await release.wait()

        monkeypatch.setattr(
            "galadril_vision.compute.tasks.PostgresClient",
            Client,
        )
        state = PostgresRuntimeState()
        config = _postgres_config()

        async with asyncio.timeout(5), asyncio.TaskGroup() as requests:
            owner = requests.create_task(get_pg_stores(config, state))
            await opening.wait()

            waiter = requests.create_task(get_pg_stores(config, state))
            await asyncio.sleep(0)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter

            release.set()
            stores = await owner

        assert await get_pg_stores(config, state) is stores
        assert opened == 1

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("item_count", "expected_concurrency"), [(5, 5), (20, 10)]
    )
    async def test_resolution_bounds_candidate_searches_by_pool_size(
        self, item_count: int, expected_concurrency: int
    ) -> None:
        """Limits simultaneous searches to the available rows and pool slots."""
        active = 0
        peak = 0

        async def search(**_options: object) -> tuple[IdentityCandidate, ...]:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0)
            finally:
                active -= 1
            return ()

        find_candidates = AsyncMock(side_effect=search)
        vector_store = AsyncMock(spec_set=VectorStore)
        vector_store.find_resolution_candidates = find_candidates
        with patch(
            "galadril_vision.compute.tasks.get_pg_stores",
            return_value=(None, vector_store, None),
        ):
            result = await resolve_entities_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(max_connections=10),
                inference_results=[{"prediction": {"embedding": [0.125]}}]
                * item_count,
                tenant_ids=["acme"] * item_count,
                modality="image",
                threshold=0.8,
            )

        assert len(result) == item_count
        assert find_candidates.await_count == item_count
        assert peak == expected_concurrency

    @pytest.mark.anyio
    async def test_entity_index_binds_source_without_identity_inference(
        self,
    ) -> None:
        """Two index spaces share one source without comparing index vectors."""
        stores = AsyncMock(
            side_effect=AssertionError("Unexpected identity lookup")
        )
        provenance = {
            "embedding_profile": "a" * 64,
            "embedding_execution_id": "b" * 64,
            "embedding_artifact_sha256": "c" * 64,
            "model_name": "fixture/encoder.v1",
            "model_version": "1.2",
        }

        async def resolve(vector: list[float]) -> list[list[dict[str, object]]]:
            return await resolve_entities_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(),
                inference_results=[
                    {
                        **provenance,
                        "prediction": {"embedding": vector, "modality": "text"},
                    }
                ],
                records=[{"record_id": "r" * 252}],
                tenant_ids=["acme"],
                modality="text",
                threshold=0.8,
                candidate_top_k=3,
            )

        runtime = GolRuntimeManager(_ComputeGateway())
        async with runtime.bind(
            _COMPUTE_REQUEST, GolBlockContract(), admission="fixture-admission"
        ):
            with patch(
                "galadril_vision.compute.tasks.get_pg_stores", new=stores
            ):
                ((item,),) = await resolve([1.0] + [0.0] * 1023)
                assert all(
                    item[key] == value for key, value in provenance.items()
                )
                assert item["modality"] == "text"
                with pytest.raises(ValueError):
                    await resolve([1.0])
                with pytest.raises(ValueError):
                    await resolve([1.00008] + [0.0] * 1023)
                provenance["embedding_profile"] = "d" * 64
                ((other,),) = await resolve([0.0, 1.0] + [0.0] * 1022)
                assert item["resolved_entity_id"] == other["resolved_entity_id"]
                assert "licorne_identity_id" not in other
                stores.assert_not_awaited()
        with pytest.raises(GolDenied):
            await resolve([1.0] + [0.0] * 1023)

    @pytest.mark.anyio
    async def test_resolve_entities_batch(self) -> None:
        """Evaluates resolution routing when executing vector embedding similarity searches."""
        state = PostgresRuntimeState()
        cfg = _postgres_config()

        mock_v_store = AsyncMock()
        mock_v_store.find_resolution_candidates = AsyncMock(
            return_value=[IdentityCandidate("ent_abc", 0.95, "face")]
        )

        inference_results: list[dict[str, object]] = [
            {"error": "skip_me"},
            {
                "prediction": {
                    "faces": [{"embedding": [0.1] * 1024, "model_name": "face"}]
                },
                "model_name": "m",
                "model_version": "3",
                "raw_modality": "image",
                "confidence": 0.9,
            },
        ]
        tenant_ids = ["acme", "acme"]

        with patch(
            "galadril_vision.compute.tasks.get_pg_stores",
            return_value=(MagicMock(), mock_v_store, MagicMock()),
        ):
            res = await resolve_entities_batch(
                state=state,
                postgres_config=cfg,
                inference_results=inference_results,
                tenant_ids=tenant_ids,
                modality="f",
                threshold=0.8,
            )
            assert len(res) == 2
            assert res[0] == []
            assert res[1][0]["resolved_entity_id"] == "ent_abc"
            assert res[1][0]["is_unknown"] is False
            assert res[1][0]["model_version"] == "3"
            assert res[1][0]["raw_modality"] == "image"
            assert res[1][0]["confidence"] == 0.9

    @pytest.mark.anyio
    @pytest.mark.parametrize("first_created", [False, True])
    @pytest.mark.parametrize("concurrency", [2, 8])
    async def test_overlapping_resolves_share_a_durable_identity_candidate(
        self,
        first_created: bool,
        concurrency: int,
    ) -> None:
        """Confirms concurrent lookups before publishing a single prototype."""

        class CandidateStore(VectorStore):
            def __init__(self) -> None:
                super().__init__(MagicMock(), _postgres_config())
                self.lock = asyncio.Lock()
                self.initial_lookups = 0
                self.both_searching = asyncio.Event()
                self.prototype: tuple[str, int, tuple[float, ...]] | None = None

            @asynccontextmanager
            async def resolution_transaction(
                self, tenant_id: str, modality: str
            ) -> AsyncGenerator[AsyncConnection[TupleRow]]:
                assert tenant_id == "acme"
                assert modality == "face"
                async with self.lock:
                    yield MagicMock(spec=AsyncConnection)

            async def discover_resolution_candidates(
                self,
                embedding: Sequence[float],
                modality: str,
                tenant_id: str,
                top_k: int,
                *,
                connection: AsyncConnection[TupleRow] | None = None,
            ) -> CandidateSnapshot:
                assert connection is None
                assert not self.lock.locked()
                assert tenant_id == "acme"
                assert modality == "face"
                assert top_k == 8
                assert len(embedding) == 1024
                prototype = self.prototype
                self.initial_lookups += 1
                if self.initial_lookups == concurrency:
                    self.both_searching.set()
                await asyncio.wait_for(self.both_searching.wait(), timeout=1)
                if prototype is None:
                    return CandidateSnapshot((), ())
                entity_id, identity_id, _ = prototype
                return CandidateSnapshot(
                    (
                        IdentityCandidate(
                            entity_id, 0.99, modality, identity_id
                        ),
                    ),
                    ((entity_id, "revision"),),
                )

            async def confirm_resolution_candidates(
                self,
                connection: object,
                tenant_id: str,
                modality: str,
                snapshot: CandidateSnapshot,
            ) -> bool:
                assert self.lock.locked()
                return bool(snapshot.revisions) == (self.prototype is not None)

            async def store_identity_prototype_on_connection(
                self,
                connection: object,
                *,
                tenant_id: str,
                modality: str,
                embedding: Sequence[float],
                decision: ResolutionDecision,
                observation_key: str,
                spatial: SpatialEvidence | None = None,
                effects: list[GolEffect] | None = None,
            ) -> None:
                assert connection is not None
                assert tenant_id == "acme"
                assert modality == "face"
                assert observation_key.endswith(":face:0")
                assert decision.entity_id is not None
                assert decision.licorne_identity_id is not None
                self.prototype = (
                    decision.entity_id,
                    decision.licorne_identity_id,
                    tuple(embedding),
                )

        class Resolver:
            candidate_counts: list[int] = []

            async def resolve(
                self, request: ResolutionRequest
            ) -> ResolutionDecision:
                self.candidate_counts.append(len(request.candidates))
                created = not request.candidates and first_created
                return ResolutionDecision(
                    entity_id="licorne_0000000000000007",
                    action="create" if created else "assign",
                    licorne_identity_id=7,
                    observation_id=1,
                    decision_id=1,
                    inference_id=1,
                    probabilities=(),
                    selected_probability=0.99,
                    created_identity=created,
                    final_version=1,
                    h3_cell=None,
                    iterations=1,
                    residual=0.0,
                    exact=True,
                )

        store = CandidateStore()
        state = PostgresRuntimeState()

        async def resolve(record_id: str) -> list[list[dict[str, object]]]:
            return await resolve_entities_batch(
                state=state,
                postgres_config=_postgres_config(),
                inference_results=[
                    {
                        "prediction": {
                            "faces": [
                                {
                                    "embedding": [0.1] * 1024,
                                    "model_name": "face",
                                }
                            ]
                        },
                        "model_name": "face",
                    }
                ],
                tenant_ids=["acme"],
                modality="face",
                threshold=0.85,
                resolver=Resolver(),
                records=[{"record_id": record_id}],
            )

        with patch(
            "galadril_vision.compute.tasks.get_pg_stores",
            return_value=(MagicMock(), store, MagicMock()),
        ):
            results = await asyncio.gather(
                *(resolve(str(index)) for index in range(concurrency))
            )

        assert store.prototype is not None
        assert store.initial_lookups == 2 * concurrency - 1
        assert Resolver.candidate_counts.count(0) == concurrency
        assert Resolver.candidate_counts.count(1) == concurrency - 1
        assert (
            len({str(result[0][0]["resolved_entity_id"]) for result in results})
            == 1
        )
        assert sum(
            bool(result[0][0]["licorne_created_identity"]) for result in results
        ) == int(first_created)

    @pytest.mark.anyio
    @pytest.mark.parametrize("native", [False, True])
    @pytest.mark.parametrize(
        ("failure", "reason"),
        [
            (TimeoutError(), "deadline"),
            (OSError(), "backend"),
            (
                GolDenied(
                    "read refused",
                    diagnostic_code="access_denied",
                    occurrence_id=uuid4(),
                ),
                None,
            ),
            (GolUnavailable("no decision", occurrence_id=uuid4()), None),
        ],
    )
    async def test_candidate_search_failure_cannot_create_identity(
        self, failure: Exception, reason: str | None, native: bool
    ) -> None:
        """A failed candidate lookup cannot be mistaken for an empty domain."""
        lookup = AsyncMock(side_effect=failure)
        publish = AsyncMock()
        vector_store = MagicMock(
            spec=VectorStore,
            find_resolution_candidates=lookup,
            discover_resolution_candidates=lookup,
            store_identity_prototype_on_connection=publish,
        )
        infer = AsyncMock()
        resolver = MagicMock(resolve=infer) if native else None
        warning = MagicMock()

        expected = (
            type(failure)
            if isinstance(failure, (GolError, TimeoutError))
            else IdentityResolutionError
        )
        with (
            patch(
                "galadril_vision.compute.tasks.get_pg_stores",
                return_value=(MagicMock(), vector_store, MagicMock()),
            ),
            patch("galadril_vision.compute.tasks.logger.warning", new=warning),
            pytest.raises(expected) as caught,
        ):
            await resolve_entities_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(),
                inference_results=[
                    {
                        "prediction": {
                            "faces": [
                                {"embedding": [0.1], "model_name": "face"}
                            ]
                        }
                    }
                ],
                tenant_ids=["acme"],
                modality="face",
                threshold=0.8,
                resolver=resolver,
            )

        lookup.assert_awaited_once()
        if isinstance(failure, (GolError, TimeoutError)):
            assert caught.value is failure
        else:
            message = "candidate discovery" if native else "refusing to create"
            assert message in str(caught.value)
        if reason is None:
            warning.assert_not_called()
        else:
            warning.assert_called_once_with(
                "identity.candidate_search.failed", reason=reason
            )
        infer.assert_not_awaited()
        publish.assert_not_awaited()

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("relation", "subject", "resource", "outcome"),
        [
            ("parent", "tenant:acme", "raw:acme/source/object", "persisted"),
            ("owner", "user:alice", "raw:acme/source/object", "persisted"),
            (
                "reader",
                "group:acme/legal",
                "raw:acme/source/object",
                "persisted",
            ),
            pytest.param(
                "parent",
                "tenant:acme",
                "raw:acme/source/object",
                "conflict",
                id="identity-remapping",
            ),
            (["parent"], "tenant:acme", "raw:acme/source/object", "rejected"),
            ("parent", "tenant:acme", "raw:acme/", "rejected"),
            ("parent", "tenant:acme", "raw:other/source/object", "rejected"),
            pytest.param(
                "parent",
                "tenant:acme",
                "raw:acme/source/other-object",
                "rejected",
                id="different-observation-resource",
            ),
            ("parent", "tenant:other", "raw:acme/source/object", "rejected"),
            ("owner", "tenant:acme", "raw:acme/source/object", "rejected"),
            ("reader", "user:", "raw:acme/source/object", "rejected"),
            ("reader", ":alice", "raw:acme/source/object", "rejected"),
        ],
    )
    async def test_sink_to_db_batch(
        self,
        relation: object,
        subject: str,
        resource: str,
        outcome: Literal["persisted", "rejected", "conflict"],
    ) -> None:
        """Require valid relationships and reject identity remapping."""
        state = PostgresRuntimeState()
        cfg = _postgres_config()

        writes: list[tuple[str, str, str]] = []
        identity_links: list[tuple[str, str, int, int]] = []
        fetch_identity = AsyncMock(
            return_value=None if outcome == "conflict" else (41,)
        )
        identity_cursor = MagicMock(fetchone=fetch_identity)

        async def execute_sql(
            statement: str,
            values: tuple[str, str, str] | tuple[str, str, int, int],
        ) -> MagicMock | None:
            assert held, "SQL escaped the host-retained effect boundary"
            if len(values) == 4:
                assert "INSERT INTO identity_links" in statement
                identity_links.append(values)
                return identity_cursor

            assert "INSERT INTO authz_outbox" in statement
            writes.append(values)
            return None

        execute = AsyncMock(side_effect=execute_sql)
        conn = MagicMock(
            execute=execute, transaction=MagicMock(return_value=nullcontext())
        )
        client = MagicMock(
            spec=PostgresClient,
            tenant_connection=MagicMock(return_value=nullcontext(conn)),
        )
        held = False
        admitted_effects: list[GolEffect] = []
        events: list[EventRecord] = []
        vertices: list[GraphVertex] = []
        embedding_batches: list[list[tuple[EntityEmbedding, str]]] = []

        @asynccontextmanager
        async def protected(
            effects: list[GolEffect], **_kwargs: object
        ) -> AsyncGenerator[tuple[str, ...]]:
            nonlocal held
            admitted_effects.extend(effects)
            held = True
            try:
                yield (
                    "receipt-event",
                    "receipt-entity",
                    "receipt-edge",
                    "receipt-state",
                    "receipt-embedding",
                )
            finally:
                held = False

        async def insert_event(_conn: object, event: EventRecord) -> None:
            assert held, "SQL escaped the host-retained effect boundary"
            events.append(event)

        async def store_vertex(_conn: object, vertex: GraphVertex) -> None:
            vertices.append(vertex)

        async def store_embeddings(
            _conn: object,
            batch: list[tuple[EntityEmbedding, str]],
            **_kwargs: object,
        ) -> None:
            embedding_batches.append(batch)

        create_edge = AsyncMock()
        graph_store = MagicMock(
            spec=GraphStore,
            insert_event_on_connection=insert_event,
            ensure_vertex_on_connection=store_vertex,
            create_edge_on_connection=create_edge,
        )
        vector_store = MagicMock(
            spec=VectorStore,
            store_embeddings_batch_on_connection=store_embeddings,
        )

        resolved_items: list[list[dict[str, object]]] = [
            [
                {
                    "resolved_entity_id": "ent_1",
                    "gol_value": {"name": "Alice"},
                    "embedding": [0.1] * 1024,
                    "entity_type": "User",
                    "licorne_identity_id": 41,
                    "licorne_version": "2",
                    "h3_cell": 17,
                }
            ]
        ]
        record_ids = ["rec_1"]
        sources = ["s3"]
        tenant_ids = ["acme"]
        event_types = ["OBSERVATION"]

        raw_payloads: list[dict[str, object] | None] = [
            {
                "authz": {
                    "tuples": [
                        {
                            "resource": resource,
                            "relation": relation,
                            "subject": subject,
                        }
                    ],
                    "requested_resource": "raw:acme/source/object",
                },
                "metadata": {
                    "source_kind": "email",
                    "evidence_v1": {
                        "originator": "alice@example.org",
                        "title": "Meeting",
                        "correlation_id": "<one@example.org>",
                    },
                    "password": "must-never-index",
                },
            }
        ]

        reference = GolReference(
            tenant_id="acme",
            ontology_id="domain",
            ontology_version="1.0.0",
            source_revision="s",
            generation_id="g",
            symbol_key="domain::Entity",
            symbol_kind=GolSymbolKind.ENTITY,
        )

        def keep_scoped_id(value: str) -> str:
            return value

        with (
            patch(
                "galadril_ontology.active_gol_source_object_id",
                return_value="raw:acme/source/object",
            ),
            patch(
                "galadril_ontology.protected_gol_effects", side_effect=protected
            ) as guard,
            patch(
                "galadril_ontology.scoped_instance_id",
                return_value="scoped-event",
            ),
            patch(
                "galadril_vision.common.eskg.scoped_instance_id",
                new=keep_scoped_id,
            ),
            patch(
                "galadril_vision.compute.tasks.resolve_gol_reference",
                return_value=reference,
            ),
            patch(
                "galadril_vision.compute.tasks.get_pg_stores",
                return_value=(client, vector_store, graph_store),
            ),
        ):
            write = sink_to_db_batch(
                state=state,
                postgres_config=cfg,
                resolved_items=resolved_items,
                record_ids=record_ids,
                sources=sources,
                tenant_ids=tenant_ids,
                event_types=event_types,
                raw_payloads=raw_payloads,
                entity_type="E",
                modality="m",
                edge_type="APPEARS_IN",
                state_type="s",
                gol_symbol_key="domain::Entity",
                gol_event_symbol_key="domain::Observation",
                gol_edge_symbol_key="domain::Edge",
                gol_entity_state_symbol_key="domain::State",
                gol_embedding_symbol_key="domain::Embedding",
                event_values=[{"source_id": "record"}],
                event_times=["2026-09-30T12:00:00+00:00"],
                spatials=[{"latitude": 51.0, "longitude": 2.0}],
            )

            if outcome == "rejected":
                with pytest.raises(TenantIsolationError):
                    await write
                guard.assert_not_called()
                assert events == []
                execute.assert_not_awaited()
                fetch_identity.assert_not_awaited()
                return

            if outcome == "conflict":
                with pytest.raises(
                    RuntimeError, match="different LI-ESKG identity"
                ):
                    await write
                assert identity_links == [("acme", "ent_1", 41, 2)]
                fetch_identity.assert_awaited_once()
                create_edge.assert_not_awaited()
                assert embedding_batches == []
                assert not held
                return

            assert await write == [True]
            (event,) = events
            (vertex,) = vertices
            source_metadata = event.properties["source_metadata"]
            assert isinstance(source_metadata, dict)
            assert source_metadata["originator"] == "alice@example.org"
            assert "password" not in source_metadata

            assert vertex.label == "Entity"
            assert vertex.properties["observed_type"] == "User"
            assert vertex.ontology_ref == reference
            assert vertex.properties["gol_value"] == {"name": "Alice"}
            assert vertex.properties["gol_receipt"] == "receipt-entity"
            assert event.properties["gol_receipt"] == "receipt-event"
            assert event.properties["h3_cell"] == 17
            assert event.location_coords == [51.0, 2.0]
            assert identity_links == [("acme", "ent_1", 41, 2)]
            fetch_identity.assert_awaited_once()
            assert admitted_effects[0].instance_id == "scoped-event"
            assert admitted_effects[1].instance_id == "ent_1"
            assert tuple(effect.target for effect in admitted_effects) == (
                "domain::Observation",
                "domain::Entity",
                "domain::Edge",
                "domain::State",
                "domain::Embedding",
            )
            assert guard.call_count == 1
            assert not held
            create_edge.assert_awaited_once()
            expected = [
                (resource, relation, subject),
                ("event:acme/scoped-event", "parent", "tenant:acme"),
                ("event:acme/scoped-event", "source", resource),
                ("entity_state:acme/ent_1", "parent", "tenant:acme"),
                ("entity_state:acme/ent_1", "source", resource),
            ]
            expected_payload = json.dumps(
                [
                    {
                        "tenant_id": "acme",
                        "resource": target,
                        "relation": relationship,
                        "subject": recipient,
                    }
                    for target, relationship, recipient in expected
                ],
                separators=(",", ":"),
            )
            assert writes == [("acme", "rec_1", expected_payload)]
            (batch,) = embedding_batches
            ((embedding, _entity_id),) = batch
            assert embedding.metadata["timestamp"] == (
                "2026-09-30T12:00:00+00:00"
            )


@pytest.fixture
def anyio_backend() -> str:
    """Runs async compute contracts on the production asyncio backend."""
    return "asyncio"


_UNBOUND_BATCH_CASES: list[tuple[list[str], list[dict[str, object]] | None]] = [
    ([], None),
    ([""], None),
    (["tenant:"], None),
    (["acme"], []),
    (["acme"], [{}, {}]),
]


@pytest.mark.anyio
@pytest.mark.parametrize(("tenant_ids", "records"), _UNBOUND_BATCH_CASES)
async def test_resolution_rejects_unbound_batch_rows_before_storage(
    tenant_ids: list[str],
    records: list[dict[str, object]] | None,
) -> None:
    storage = AsyncMock()

    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(TenantIsolationError),
    ):
        await resolve_entities_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            inference_results=[{"prediction": {"embedding": [0.1]}}],
            tenant_ids=tenant_ids,
            modality="image",
            threshold=0.8,
            records=records,
        )

    storage.assert_not_awaited()


@pytest.mark.anyio
async def test_failed_identity_batch_drains_sibling_candidate_searches() -> (
    None
):
    sibling_started = asyncio.Event()
    sibling_released = asyncio.Event()
    sibling_finished = asyncio.Event()
    sibling_cancelled = asyncio.Event()

    async def search(
        *, embedding: list[float], **_scope: object
    ) -> Sequence[IdentityCandidate]:
        if embedding[0] < 0.5:
            await asyncio.wait_for(sibling_started.wait(), timeout=5)
            raise RuntimeError("candidate backend failed")

        sibling_started.set()
        try:
            await sibling_released.wait()
        except asyncio.CancelledError:
            sibling_cancelled.set()
            raise
        finally:
            sibling_finished.set()
        return ()

    vector_store = AsyncMock(spec_set=VectorStore)
    vector_store.find_resolution_candidates = AsyncMock(side_effect=search)

    try:
        with (
            patch(
                "galadril_vision.compute.tasks.get_pg_stores",
                return_value=(None, vector_store, None),
            ),
            pytest.raises(
                IdentityResolutionError, match="candidate search failed"
            ),
        ):
            await resolve_entities_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(),
                inference_results=[
                    {"prediction": {"embedding": [0.1]}},
                    {"prediction": {"embedding": [0.9]}},
                ],
                tenant_ids=["acme", "acme"],
                modality="image",
                threshold=0.8,
            )
        assert sibling_cancelled.is_set()
        assert sibling_finished.is_set()
    finally:
        sibling_released.set()
        if sibling_started.is_set():
            await asyncio.wait_for(sibling_finished.wait(), timeout=5)


@pytest.mark.anyio
async def test_resolution_reports_two_failed_workers_as_a_group() -> None:
    both_searching = asyncio.Barrier(2)

    async def lookup(**_scope: object) -> Sequence[IdentityCandidate]:
        await both_searching.wait()
        raise OSError("candidate backend unavailable")

    storage = AsyncMock(
        return_value=(None, MagicMock(find_resolution_candidates=lookup), None)
    )
    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(ExceptionGroup) as failure,
    ):
        await resolve_entities_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            inference_results=[
                {"prediction": {"embedding": [0.1]}},
                {"prediction": {"embedding": [0.9]}},
            ],
            tenant_ids=["acme", "acme"],
            modality="face",
            threshold=0.8,
        )

    assert len(failure.value.exceptions) == 2
    assert all(
        isinstance(error, IdentityResolutionError)
        for error in failure.value.exceptions
    )


@pytest.mark.anyio
async def test_resolution_propagates_a_cancelled_candidate_worker() -> None:
    lookup = AsyncMock(side_effect=asyncio.CancelledError)
    storage = AsyncMock(
        return_value=(None, MagicMock(find_resolution_candidates=lookup), None)
    )
    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(asyncio.CancelledError),
    ):
        await resolve_entities_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            inference_results=[{"prediction": {"embedding": [0.1]}}],
            tenant_ids=["acme"],
            modality="face",
            threshold=0.8,
        )

    lookup.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("threshold", "candidate_top_k", "message"),
    [
        (-1.1, 8, "midpoint"),
        (1.1, 8, "midpoint"),
        (0.5, 0, "candidate_top_k"),
        (0.5, 257, "candidate_top_k"),
    ],
)
async def test_resolution_rejects_invalid_candidate_limits(
    threshold: float, candidate_top_k: int, message: str
) -> None:
    storage = AsyncMock()
    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(ValueError, match=message),
    ):
        await resolve_entities_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            inference_results=[{}],
            tenant_ids=["acme"],
            modality="face",
            threshold=threshold,
            candidate_top_k=candidate_top_k,
        )

    storage.assert_not_awaited()


@pytest.mark.anyio
async def test_resolution_preserves_empty_results_without_opening_postgres() -> (
    None
):
    """Borrows aligned read-only rows and opens storage only for embeddings."""
    storage = AsyncMock()
    empty_record: Mapping[str, object] = MappingProxyType({})
    with patch("galadril_vision.compute.tasks.get_pg_stores", new=storage):
        result = await resolve_entities_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            inference_results=(
                empty_record,
                MappingProxyType({"prediction": {"text": "No embedding"}}),
            ),
            tenant_ids=("acme", "acme"),
            modality="text",
            threshold=0.5,
            records=(empty_record, empty_record),
        )

    assert result == [[], []]
    storage.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("item_fields", "edge_target", "error", "message"),
    [
        ({}, None, GolDenied, "edge and state"),
        ({"gol_symbol_key": 17}, "domain::Edge", GolDenied, "classification"),
        ({"gol_value": []}, "domain::Edge", GolDenied, "business proposal"),
        ({"embedding": [0.1]}, "domain::Edge", GolDenied, "embedding GOL"),
        (
            {"licorne_identity_id": 41, "licorne_version": {"bad": "value"}},
            "domain::Edge",
            ValueError,
            "identity version",
        ),
        (
            {"licorne_identity_id": 41, "licorne_version": 2.5},
            "domain::Edge",
            ValueError,
            "identity version",
        ),
        (
            {"licorne_identity_id": 41, "licorne_version": True},
            "domain::Edge",
            ValueError,
            "identity version",
        ),
        (
            {"licorne_identity_id": True, "licorne_version": 2},
            "domain::Edge",
            ValueError,
            "identity identifier",
        ),
        (
            {"licorne_identity_id": -1, "licorne_version": 2},
            "domain::Edge",
            ValueError,
            "identity identifier",
        ),
        (
            {"licorne_identity_id": 1 << 63, "licorne_version": 2},
            "domain::Edge",
            ValueError,
            "identity identifier",
        ),
        (
            {"licorne_identity_id": 41, "licorne_version": "-1"},
            "domain::Edge",
            ValueError,
            "identity version",
        ),
        (
            {"licorne_identity_id": 41, "licorne_version": "draft"},
            "domain::Edge",
            ValueError,
            "identity version",
        ),
        (
            {"licorne_identity_id": 41, "licorne_version": 1 << 63},
            "domain::Edge",
            ValueError,
            "identity version",
        ),
    ],
)
async def test_sink_rejects_incomplete_entity_effects_before_write_admission(
    item_fields: dict[str, object],
    edge_target: str | None,
    error: type[GolDenied] | type[ValueError],
    message: str,
) -> None:
    """A rejected entity cannot authorize or persist a partial observation."""
    authorize = MagicMock()
    storage = AsyncMock()
    with (
        patch("galadril_ontology.scoped_instance_id", return_value="event"),
        patch(
            "galadril_vision.common.eskg.scoped_instance_id",
            return_value="effect",
        ),
        patch(
            "galadril_vision.compute.tasks.resolve_gol_reference",
            return_value=None,
        ),
        patch("galadril_ontology.protected_gol_effects", new=authorize),
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(error, match=message),
    ):
        await sink_to_db_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            resolved_items=[
                [
                    {"resolved_entity_id": "entity", "gol_value": {}}
                    | item_fields
                ]
            ],
            record_ids=["record"],
            sources=["source"],
            tenant_ids=["acme"],
            event_types=["Observation"],
            raw_payloads=[None],
            entity_type="Entity",
            modality="text",
            edge_type="APPEARS_IN",
            state_type="observation",
            gol_symbol_key="domain::Entity",
            gol_event_symbol_key="domain::Observation",
            gol_edge_symbol_key=edge_target,
            gol_entity_state_symbol_key="domain::State",
            event_values=[{}],
        )

    authorize.assert_not_called()
    storage.assert_not_awaited()


_INVALID_SINK_BATCHES: list[
    tuple[
        list[str],
        str | None,
        list[dict[str, JsonValue]] | None,
        type[GolDenied] | type[TenantIsolationError],
        str,
    ]
] = [
    (
        ["acme", "other"],
        "domain::Observation",
        [{}, {}],
        TenantIsolationError,
        "cross-tenant",
    ),
    (["acme"], None, [{}], GolDenied, "explicit entity and event"),
    (
        ["acme"],
        "domain::Observation",
        None,
        GolDenied,
        "aligned GOL event proposals",
    ),
    (
        ["acme"],
        "domain::Observation",
        [],
        GolDenied,
        "aligned GOL event proposals",
    ),
    (
        ["acme"],
        "domain::Observation",
        [cast("dict[str, JsonValue]", {"invalid": object()})],
        GolDenied,
        "event proposal unavailable",
    ),
]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tenant_ids", "event_target", "event_values", "error", "message"),
    _INVALID_SINK_BATCHES,
)
async def test_sink_rejects_invalid_batches_before_opening_postgres(
    tenant_ids: list[str],
    event_target: str | None,
    event_values: list[dict[str, JsonValue]] | None,
    error: type[GolDenied] | type[TenantIsolationError],
    message: str,
) -> None:
    storage = AsyncMock()
    count = len(tenant_ids)
    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(error, match=message),
    ):
        await sink_to_db_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            resolved_items=[[] for _ in tenant_ids],
            record_ids=["record"] * count,
            sources=["source"] * count,
            tenant_ids=tenant_ids,
            event_types=["Observation"] * count,
            raw_payloads=[None] * count,
            entity_type="Entity",
            modality="text",
            edge_type="APPEARS_IN",
            state_type="observation",
            gol_symbol_key="domain::Entity",
            gol_event_symbol_key=event_target,
            event_values=event_values,
        )

    storage.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("misaligned", [None, "time", "spatial"])
async def test_sink_rejects_missing_admission_or_misaligned_inputs(
    misaligned: str | None,
) -> None:
    with patch(
        "galadril_vision.compute.tasks.get_pg_stores", new=AsyncMock()
    ) as storage:
        error = TenantIsolationError if misaligned is not None else GolDenied
        with pytest.raises(error):
            await sink_to_db_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(),
                resolved_items=[[]],
                record_ids=["record"],
                sources=["source"],
                tenant_ids=["acme"],
                event_types=["Observation"],
                raw_payloads=[{}],
                event_times=[] if misaligned == "time" else None,
                spatials=[] if misaligned == "spatial" else None,
                entity_type="Entity",
                modality="text",
                edge_type="APPEARS_IN",
                state_type="observation",
                gol_symbol_key="domain::Entity",
                gol_event_symbol_key="domain::Observation",
                event_values=[{"source_id": "record"}],
            )
        storage.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("tenant_ids", [[], ["acme"]])
async def test_empty_sink_does_not_open_a_transaction(
    tenant_ids: list[str],
) -> None:
    count = len(tenant_ids)
    storage = AsyncMock()
    lease = MagicMock(return_value=MagicMock(spec=GolLease, tenant_id="acme"))
    with (
        patch("galadril_ontology.active_gol_lease", new=lease),
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
    ):
        result = await sink_to_db_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            resolved_items=[[] for _ in tenant_ids],
            record_ids=["record"] * count,
            sources=["source"] * count,
            tenant_ids=tenant_ids,
            event_types=["Observation"] * count,
            raw_payloads=[None] * count,
            entity_type="Entity",
            modality="text",
            edge_type="APPEARS_IN",
            state_type="observation",
            gol_symbol_key="domain::Entity",
            gol_event_symbol_key="domain::Observation",
            event_values=[{} for _ in tenant_ids],
        )

    assert result == [True] * count
    assert lease.call_count == count
    storage.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("receipts", [(None,), (), ("unexpected", "extra")])
@pytest.mark.parametrize("event_only", [True, False])
async def test_sink_missing_receipt_cannot_create_database_effects(
    event_only: bool,
    receipts: tuple[str | None, ...],
) -> None:
    @asynccontextmanager
    async def issue_partial_receipts(
        effects: list[GolEffect], **_kwargs: object
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert len(effects) == 1
        yield receipts

    with (
        patch(
            "galadril_ontology.active_gol_source_object_id",
            return_value="raw:acme/source/object",
        ),
        patch(
            "galadril_ontology.scoped_instance_id", return_value="scoped-event"
        ),
        patch(
            "galadril_ontology.protected_gol_effects",
            new=issue_partial_receipts,
        ),
        patch(
            "galadril_vision.compute.tasks.resolve_gol_reference",
            return_value=None,
        ),
        patch(
            "galadril_vision.compute.tasks.get_pg_stores", new=AsyncMock()
        ) as storage,
    ):
        with pytest.raises(GolDenied):
            await sink_to_db_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(),
                resolved_items=[[] if event_only else [{}]],
                event_only=event_only,
                record_ids=["record"],
                sources=["source"],
                tenant_ids=["acme"],
                event_types=["Observation"],
                raw_payloads=[{}],
                entity_type="Entity",
                modality="text",
                edge_type="APPEARS_IN",
                state_type="observation",
                gol_symbol_key="domain::Entity",
                gol_event_symbol_key="domain::Observation",
                event_values=[{"source_id": "record"}],
            )
        storage.assert_not_awaited()


_COMPUTE_REQUEST = GolRequest(
    tenantId="acme",
    pipelineId="vision",
    pipelineRevisionId="revision",
    blockId="sink",
    sourceObjectId="raw:acme/source/object",
)


class _ComputeGateway:
    """Connects the real task-local admission scope to a recorded write permit."""

    def __init__(self) -> None:
        self.batches: list[tuple[GolEffect, ...]] = []
        self.revoked = False

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        assert admission == "fixture-admission"
        return GolLease.model_validate(
            {
                "tenantId": request.tenant_id,
                "ontologyId": "domain",
                "ontologyVersion": "1.0.0",
                "sourceRevision": "revision",
                "generationId": "generation",
                "contextId": "opaque-context",
                "symbols": [
                    {
                        "key": "domain::Entity",
                        "name": "Entity",
                        "kind": "entity",
                        "version": "1.0.0",
                    },
                    {
                        "key": "domain::Observation",
                        "name": "Observation",
                        "kind": "entity",
                        "version": "1.0.0",
                    },
                ],
            }
        )

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str, ...]]:
        assert request == _COMPUTE_REQUEST
        assert selected.tenant_id == request.tenant_id
        assert admission == "fixture-admission"
        if self.revoked:
            raise GolDenied("GOL fixture admission expired")
        self.batches.append(tuple(effects))
        yield tuple("fixture-receipt" for _ in effects)

    async def resume(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected replay admission")

    def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected signed read")


def _intake_payload(source: str) -> dict[str, object]:
    return {
        "authz": {
            "requested_resource": source,
            "tuples": [
                {
                    "resource": source,
                    "relation": "reader",
                    "subject": "user:reader",
                }
            ],
        }
    }


async def _sink_record(
    *,
    items: list[dict[str, object]],
    tenant_id: str = "acme",
    event_only: bool = False,
    raw_payload: dict[str, object] | None = None,
) -> list[bool]:
    return await sink_to_db_batch(
        state=PostgresRuntimeState(),
        postgres_config=_postgres_config(),
        resolved_items=[items],
        event_only=event_only,
        record_ids=["observation"],
        sources=["source"],
        tenant_ids=[tenant_id],
        event_types=["Observation"],
        raw_payloads=[raw_payload],
        entity_type="Entity",
        modality="text",
        edge_type="APPEARS_IN",
        state_type="observation",
        gol_symbol_key="domain::Entity",
        gol_event_symbol_key="domain::Observation",
        gol_edge_symbol_key="domain::Edge",
        gol_entity_state_symbol_key="domain::State",
        event_values=[{"source_id": "observation"}],
    )


@pytest.mark.anyio
async def test_partition_event_requires_tenant_bound_admission() -> None:
    """No partition event may create a link to a caller-selected resource."""
    with patch(
        "galadril_vision.compute.tasks.get_pg_stores", new=AsyncMock()
    ) as storage:
        with pytest.raises(GolDenied, match="require GOL admission"):
            await _sink_record(items=[], event_only=True)
        for source in ("raw:other/a", "raw:acme/", "raw:acme/file#reader"):
            with (
                patch(
                    "galadril_ontology.active_gol_source_object_id",
                    return_value=source,
                ),
                pytest.raises(TenantIsolationError, match="Partition source"),
            ):
                await _sink_record(items=[], event_only=True)
        storage.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("with_payload", [False, True])
async def test_partition_event_links_only_the_admitted_source(
    with_payload: bool,
) -> None:
    """Derived event access must survive input stripping without granting raw access."""
    source = _COMPUTE_REQUEST.source_object_id
    gateway = _ComputeGateway()
    runtime = GolRuntimeManager(gateway)
    records: list[str] = []

    async def write(statement: str, values: tuple[str, str, str]) -> None:
        assert "INSERT INTO authz_outbox" in statement
        records.append(values[2])

    conn = MagicMock(
        execute=write, transaction=MagicMock(return_value=nullcontext())
    )
    stores = (
        MagicMock(
            spec=PostgresClient,
            tenant_connection=MagicMock(return_value=nullcontext(conn)),
        ),
        MagicMock(spec=VectorStore),
        MagicMock(spec=GraphStore),
    )
    with patch(
        "galadril_vision.compute.tasks.get_pg_stores", return_value=stores
    ):
        async with runtime.bind(
            _COMPUTE_REQUEST, GolBlockContract(), admission="fixture-admission"
        ):
            assert await _sink_record(
                items=[],
                event_only=True,
                raw_payload=_intake_payload(source) if with_payload else None,
            ) == [True]

    assert len(gateway.batches) == 1
    (payload,) = records
    links = TypeAdapter(list[dict[str, str]]).validate_json(
        payload, strict=True
    )
    assert len(links) == 2
    assert len({link["resource"] for link in links}) == 1
    assert all(
        link["resource"].startswith("event:acme/")
        and link["tenant_id"] == "acme"
        for link in links
    )
    assert {(link["relation"], link["subject"]) for link in links} == {
        ("source", source),
        ("parent", "tenant:acme"),
    }


@pytest.mark.anyio
async def test_admitted_source_disappears_from_an_inherited_context() -> None:
    gateway = _ComputeGateway()
    runtime = GolRuntimeManager(gateway)
    inherited_scope = asyncio.Event()
    release = asyncio.Event()

    async def read_after_scope_exit() -> str | None:
        assert (
            active_gol_source_object_id() == _COMPUTE_REQUEST.source_object_id
        )
        inherited_scope.set()
        await release.wait()
        return active_gol_source_object_id()

    assert active_gol_source_object_id() is None
    async with asyncio.TaskGroup() as group:
        async with runtime.bind(
            _COMPUTE_REQUEST, GolBlockContract(), admission="fixture-admission"
        ):
            child = group.create_task(read_after_scope_exit())
            await inherited_scope.wait()
        release.set()

    assert child.result() is None
    assert active_gol_source_object_id() is None


@pytest.mark.anyio
@pytest.mark.parametrize("admitted", [False, True])
async def test_sink_without_a_live_permit_cannot_open_storage(
    admitted: bool,
) -> None:
    gateway = _ComputeGateway()
    gateway.revoked = True
    runtime = GolRuntimeManager(gateway)
    storage = AsyncMock(side_effect=RuntimeError("unexpected storage access"))
    scope = (
        runtime.bind(
            _COMPUTE_REQUEST, GolBlockContract(), admission="fixture-admission"
        )
        if admitted
        else nullcontext()
    )
    with patch("galadril_vision.compute.tasks.get_pg_stores", new=storage):
        async with scope:
            with pytest.raises(
                GolDenied,
                match="admission expired"
                if admitted
                else "requires GOL admission",
            ):
                await _sink_record(
                    items=[{}],
                    raw_payload=_intake_payload(
                        _COMPUTE_REQUEST.source_object_id
                    ),
                )

    storage.assert_not_awaited()


@pytest.mark.anyio
async def test_sink_requires_the_admitted_source_for_intake_relationships() -> (
    None
):
    gateway = _ComputeGateway()
    runtime = GolRuntimeManager(gateway)
    storage = AsyncMock(side_effect=RuntimeError("unexpected storage access"))
    with patch("galadril_vision.compute.tasks.get_pg_stores", new=storage):
        async with runtime.bind(
            _COMPUTE_REQUEST, GolBlockContract(), admission="fixture-admission"
        ):
            with pytest.raises(TenantIsolationError, match="GOL admission"):
                await _sink_record(
                    items=[{}],
                    raw_payload=_intake_payload("raw:acme/source/other"),
                )

    storage.assert_not_awaited()
    assert not gateway.batches


@pytest.mark.anyio
async def test_sink_requires_admission_for_nonempty_foreign_noop() -> None:
    gateway = _ComputeGateway()
    runtime = GolRuntimeManager(gateway)
    storage = AsyncMock()
    with patch("galadril_vision.compute.tasks.get_pg_stores", new=storage):
        async with runtime.bind(
            _COMPUTE_REQUEST, GolBlockContract(), admission="fixture-admission"
        ):
            with pytest.raises(GolDenied, match="GOL admission"):
                await _sink_record(items=[], tenant_id="other")

    storage.assert_not_awaited()
    assert not gateway.batches


@pytest.mark.anyio
@pytest.mark.parametrize("tenant", ["other", "", 4, None])
async def test_resolution_rejects_invalid_record_tenant_before_opening_pool(
    tenant: object,
) -> None:
    storage = AsyncMock(side_effect=RuntimeError("unexpected storage access"))
    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        pytest.raises(TenantIsolationError, match="record tenant"),
    ):
        await resolve_entities_batch(
            state=PostgresRuntimeState(),
            postgres_config=_postgres_config(),
            inference_results=[{"prediction": {"embedding": [0.1]}}],
            tenant_ids=["acme"],
            modality="text",
            threshold=0.5,
            records=[{"tenant_id": tenant, "record_id": "observation"}],
        )

    storage.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("entities", "embedding", "expected_effects"),
    [(21, False, 64), (21, True, None), (22, False, None)],
)
async def test_sink_preserves_the_atomic_permit_budget(
    entities: int, embedding: bool, expected_effects: int | None
) -> None:
    storage = AsyncMock(
        return_value=PostgresStores(
            MagicMock(
                spec=PostgresClient,
                tenant_connection=MagicMock(
                    return_value=nullcontext(
                        MagicMock(
                            transaction=MagicMock(return_value=nullcontext())
                        )
                    )
                ),
            ),
            MagicMock(spec=VectorStore),
            MagicMock(spec=GraphStore),
        )
    )
    admitted: list[int] = []

    @asynccontextmanager
    async def protect(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str, ...]]:
        assert tenant_id == "acme"
        admitted.append(len(effects))
        yield ("receipt",) * len(effects)

    with (
        patch("galadril_vision.compute.tasks.get_pg_stores", new=storage),
        patch("galadril_ontology.protected_gol_effects", new=protect),
        patch("galadril_ontology.scoped_instance_id", return_value="event"),
        patch(
            "galadril_vision.common.eskg.scoped_instance_id", side_effect=str
        ),
        patch(
            "galadril_vision.compute.tasks.resolve_gol_reference",
            return_value=None,
        ),
    ):
        items: list[dict[str, object]] = [
            {"resolved_entity_id": f"entity-{i}", "gol_value": {}}
            for i in range(entities)
        ]
        if embedding:
            items[-1]["embedding"] = [0.1]
        if expected_effects is not None:
            assert await _sink_record(items=items) == [True]
            assert admitted == [expected_effects]
            storage.assert_awaited_once()
        else:
            with pytest.raises(GolDenied, match="effect budget"):
                await _sink_record(items=items)
            assert admitted == []
            storage.assert_not_awaited()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
