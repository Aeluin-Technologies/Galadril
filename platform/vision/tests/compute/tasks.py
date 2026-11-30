"""Unit tests for asynchronous database pipelines, states, and graph drivers."""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from galadril_ontology import GolDenied, GolSymbolKind
from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.common.eskg import GolReference
from galadril_vision.common.exceptions import TenantIsolationError
from galadril_vision.compute.tasks import (
    PostgresRuntimeState,
    PostgresStores,
    _clone_postgres_config,
    _upsert_identity_link,
    _vector_concurrency_limit,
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

    def test_clone_postgres_config_pydantic_branch(self) -> None:
        """Tests cloning logic when processing configuration objects."""
        cfg = _postgres_config(min_connections=0, max_connections=0)

        res = _clone_postgres_config(cfg)
        assert res.min_connections == 1
        assert res.max_connections == 1
        assert res is not cfg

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
        cfg = _postgres_config()

        with (
            patch(
                "galadril_vision.compute.tasks.PostgresClient"
            ) as mock_client_cls,
            patch("galadril_vision.compute.tasks.VectorStore") as mock_v_cls,
            patch("galadril_vision.compute.tasks.GraphStore") as mock_g_cls,
        ):
            mock_client = AsyncMock()
            mock_client.connect = AsyncMock()
            mock_client_cls.return_value = mock_client
            vector_store = MagicMock(spec=VectorStore)
            graph_store = MagicMock(spec=GraphStore)
            mock_v_cls.return_value = vector_store
            mock_g_cls.return_value = graph_store

            c, v, g = await get_pg_stores(cfg, state)
            assert c == mock_client
            assert v is vector_store
            assert g is graph_store
            mock_client.connect.assert_called_once_with(
                initialize_database_infrastructure=False
            )

    @pytest.mark.anyio
    async def test_get_pg_stores_exception_handling(self) -> None:
        """Verifies that pool setup errors reset state handles before propagating."""
        state = PostgresRuntimeState()
        with patch(
            "galadril_vision.compute.tasks.PostgresClient"
        ) as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.connect.side_effect = RuntimeError(
                "Pool connection refused"
            )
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
            lambda _config: Client(),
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
            lambda _config: Client(),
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

    def test_vector_concurrency_limit(self) -> None:
        """Validates execution slots calculations against max pool constraints."""
        cfg = _postgres_config(max_connections=10)
        assert _vector_concurrency_limit(cfg, 5) == 5
        assert _vector_concurrency_limit(cfg, 20) == 10

    @pytest.mark.anyio
    async def test_identity_link_rejects_identifier_remapping(self) -> None:
        """Enforces immutable PostgreSQL to LI-ESKG identity correspondence."""
        conn = MagicMock()
        conn.execute = AsyncMock()
        cursor = AsyncMock()
        conn.execute.return_value = cursor
        cursor.fetchone.return_value = (42,)

        await _upsert_identity_link(
            conn,
            tenant_id="tenant-1",
            entity_id="person-1",
            licorne_identity_id=42,
            licorne_version=7,
        )

        cursor.fetchone.return_value = None
        with pytest.raises(RuntimeError, match="different LI-ESKG identity"):
            await _upsert_identity_link(
                conn,
                tenant_id="tenant-1",
                entity_id="person-1",
                licorne_identity_id=43,
                licorne_version=8,
            )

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
            ) -> AsyncIterator[object]:
                assert tenant_id == "acme"
                assert modality == "face"
                async with self.lock:
                    yield object()

            async def discover_resolution_candidates(
                self,
                embedding: Sequence[float],
                modality: str,
                tenant_id: str,
                top_k: int,
            ) -> CandidateSnapshot:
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
    @pytest.mark.parametrize(
        ("failure", "reason"),
        [(TimeoutError(), "deadline"), (OSError(), "backend")],
    )
    async def test_candidate_search_failure_cannot_create_identity(
        self, failure: Exception, reason: str
    ) -> None:
        """A failed candidate lookup cannot be mistaken for an empty domain."""
        state = PostgresRuntimeState()
        cfg = _postgres_config()
        mock_v_store = AsyncMock()
        mock_v_store.find_resolution_candidates.side_effect = failure

        inference_results: list[dict[str, object]] = [
            {
                "prediction": {
                    "faces": [{"embedding": [0.1], "model_name": "face"}]
                }
            }
        ]

        with (
            patch(
                "galadril_vision.compute.tasks.get_pg_stores",
                return_value=(MagicMock(), mock_v_store, MagicMock()),
            ),
            patch("galadril_vision.compute.tasks.logger") as logger,
        ):
            with pytest.raises(
                IdentityResolutionError, match="refusing to create"
            ):
                await resolve_entities_batch(
                    state=state,
                    postgres_config=cfg,
                    inference_results=inference_results,
                    tenant_ids=["acme"],
                    modality="f",
                    threshold=0.8,
                )
            logger.warning.assert_called_once_with(
                "identity.candidate_search.failed", reason=reason
            )

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("relation", "subject", "resource", "accepted"),
        [
            ("parent", "tenant:acme", "raw:acme/source/object", True),
            ("owner", "user:alice", "raw:acme/source/object", True),
            ("reader", "group:acme/legal", "raw:acme/source/object", True),
            (["parent"], "tenant:acme", "raw:acme/source/object", False),
            ("parent", "tenant:acme", "raw:acme/", False),
            ("parent", "tenant:acme", "raw:other/source/object", False),
            ("parent", "tenant:other", "raw:acme/source/object", False),
            ("owner", "tenant:acme", "raw:acme/source/object", False),
            ("reader", "user:", "raw:acme/source/object", False),
            ("reader", ":alice", "raw:acme/source/object", False),
        ],
    )
    async def test_sink_to_db_batch(
        self, relation: object, subject: str, resource: str, accepted: bool
    ) -> None:
        """Require structurally valid relationships before any storage effect."""
        state = PostgresRuntimeState()
        cfg = _postgres_config()

        writes: list[tuple[str, str, str]] = []

        async def write_outbox(
            _statement: str, values: tuple[str, str, str]
        ) -> None:
            writes.append(values)

        mock_conn = MagicMock()
        mock_conn.execute = AsyncMock(side_effect=write_outbox)
        mock_tx = MagicMock()
        mock_conn.transaction.return_value = mock_tx

        mock_client = MagicMock()
        mock_client.tenant_connection.return_value.__aenter__.return_value = (
            mock_conn
        )

        mock_v_store = AsyncMock(spec_set=VectorStore)
        mock_g_store = AsyncMock(spec_set=GraphStore)
        mock_g_store.insert_event_on_connection = AsyncMock()
        mock_g_store.ensure_vertex_on_connection = AsyncMock()
        mock_g_store.create_edge_on_connection = AsyncMock()

        held = [False]

        @asynccontextmanager
        async def protected(
            effects: tuple[object, ...], **kwargs: object
        ) -> AsyncIterator[tuple[str, ...]]:
            held[0] = True
            try:
                yield tuple(
                    f"receipt-{kind}"
                    for kind in (
                        "event",
                        "entity",
                        "edge",
                        "state",
                        "embedding",
                    )
                )
            finally:
                held[0] = False

        async def insert_event(*args: object, **kwargs: object) -> None:
            assert held[0], "SQL escaped the host-retained effect boundary"

        mock_g_store.insert_event_on_connection.side_effect = insert_event
        resolved_items: list[list[dict[str, object]]] = [
            [
                {
                    "resolved_entity_id": "ent_1",
                    "gol_value": {"name": "Alice"},
                    "embedding": [0.1] * 1024,
                    "entity_type": "User",
                }
            ]
        ]
        record_ids = ["rec_1"]
        sources = ["s3"]
        tenant_ids = ["acme"]
        event_types = ["OBSERVATION"]

        # Keep the fixture explicit to satisfy invariant collection typing.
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
                }
            }
        ]

        raw_payloads[0]["metadata"] = {
            "source_kind": "email",
            "sender": "alice@example.org",
            "subject": "Meeting",
            "message_id": "<one@example.org>",
            "password": "must-never-index",
        }

        reference = GolReference(
            tenant_id="acme",
            ontology_id="domain",
            ontology_version="1.0.0",
            source_revision="s",
            generation_id="g",
            symbol_key="domain::Entity",
            symbol_kind=GolSymbolKind.ENTITY,
        )
        with (
            patch(
                "galadril_ontology.protected_gol_effects", side_effect=protected
            ) as guard,
            patch(
                "galadril_ontology.scoped_instance_id",
                return_value="scoped-event",
            ),
            patch(
                "galadril_vision.common.eskg.scoped_instance_id",
                side_effect=lambda value: value,
            ),
            patch(
                "galadril_vision.compute.tasks.resolve_gol_reference",
                return_value=reference,
            ),
            patch(
                "galadril_vision.compute.tasks.get_pg_stores",
                return_value=(mock_client, mock_v_store, mock_g_store),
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
            )

            if not accepted:
                with pytest.raises(TenantIsolationError):
                    await write
                guard.assert_not_called()
                mock_g_store.insert_event_on_connection.assert_not_awaited()
                mock_conn.execute.assert_not_awaited()
                return

            assert await write == [True]
            mock_g_store.insert_event_on_connection.assert_called_once()
            event = mock_g_store.insert_event_on_connection.await_args.args[1]
            assert (
                event.properties["source_metadata"]["sender"]
                == "alice@example.org"
            )
            assert "password" not in event.properties["source_metadata"]

            mock_g_store.ensure_vertex_on_connection.assert_called_once()
            vertex = mock_g_store.ensure_vertex_on_connection.await_args.args[1]
            assert vertex.label == "Entity"
            assert vertex.properties["observed_type"] == "User"
            assert vertex.ontology_ref == reference
            assert vertex.properties["gol_value"] == {"name": "Alice"}
            assert vertex.properties["gol_receipt"] == "receipt-entity"
            assert event.properties["gol_receipt"] == "receipt-event"
            assert guard.call_args.args[0][0].instance_id == "scoped-event"
            assert guard.call_args.args[0][1].instance_id == "ent_1"
            assert tuple(
                effect.target for effect in guard.call_args.args[0]
            ) == (
                "domain::Observation",
                "domain::Entity",
                "domain::Edge",
                "domain::State",
                "domain::Embedding",
            )
            assert guard.call_count == 1
            assert held == [False]
            mock_g_store.create_edge_on_connection.assert_called_once()
            mock_conn.execute.assert_called_once()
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
            embedding = mock_v_store.store_embeddings_batch_on_connection.await_args.args[
                1
            ][0][0]
            assert embedding.metadata["timestamp"] == (
                "2026-09-30T12:00:00+00:00"
            )


@pytest.fixture
def anyio_backend() -> str:
    """Runs async compute contracts on the production asyncio backend."""
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tenant_ids", "records"),
    [
        ([], None),
        ([""], None),
        (["tenant:"], None),
        (["acme"], []),
        (["acme"], [{}, {}]),
    ],
)
async def test_resolution_rejects_unbound_batch_rows_before_storage(
    tenant_ids: list[str],
    records: list[dict[str, object]] | None,
) -> None:
    vector_store = AsyncMock(spec_set=VectorStore)
    vector_store.find_resolution_candidates.return_value = []
    storage = AsyncMock(return_value=(None, vector_store, None))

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
    vector_store.find_resolution_candidates.side_effect = search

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
async def test_sink_missing_admission_creates_no_database_effects() -> None:
    with patch(
        "galadril_vision.compute.tasks.get_pg_stores", new=AsyncMock()
    ) as storage:
        with pytest.raises(GolDenied):
            await sink_to_db_batch(
                state=PostgresRuntimeState(),
                postgres_config=_postgres_config(),
                resolved_items=[[]],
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


@pytest.mark.anyio
async def test_sink_missing_receipt_cannot_create_database_effects() -> None:
    @asynccontextmanager
    async def no_receipt(
        *args: object, **kwargs: object
    ) -> AsyncIterator[tuple[None]]:
        yield (None,)

    with (
        patch(
            "galadril_ontology.scoped_instance_id", return_value="scoped-event"
        ),
        patch(
            "galadril_ontology.protected_gol_effects",
            side_effect=no_receipt,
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
                resolved_items=[[{}]],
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
