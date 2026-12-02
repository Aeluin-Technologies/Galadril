"""Tests for Vision's ESKG-to-Amarth observation bridge."""

import asyncio
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from galadril_ontology import GolDenied, GolEffect
from galadril_vision.causal.runner import (
    AmarthCausalRunner,
    CausalJobError,
    CausalSliceSpec,
    _build_observation_window,
    _cache_get,
    _cache_put,
    _causal_run_value,
    _load_embedding_rows,
    _load_event_rows,
    _load_state_rows,
    _numeric_properties,
    build_slice_spec_from_step_params,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.graph import GraphStore


class _Cursor:
    async def fetchone(self) -> None:
        return None

    async def fetchall(self) -> list[tuple[object, ...]]:
        return []


class _Connection:
    def __init__(self) -> None:
        self.statements = 0

    async def execute(
        self, query: str, parameters: tuple[object, ...]
    ) -> _Cursor:
        assert query.count("%s") == len(parameters)
        assert "$1" not in query
        self.statements += 1
        return _Cursor()


class _Client:
    def __init__(self) -> None:
        self.connection = _Connection()
        self.pg: PostgresClient = Mock(
            spec=PostgresClient, tenant_connection=self.tenant_connection
        )

    @asynccontextmanager
    async def tenant_connection(
        self, tenant_id: str
    ) -> AsyncGenerator[_Connection]:
        assert tenant_id == "tenant-a"
        yield self.connection


@pytest.mark.usefixtures("admitted_sql_transport")
def test_causal_queries_use_psycopg_placeholders() -> None:
    """Keeps every causal SQL path compatible with the live psycopg pool."""
    client = _Client()
    pg = client.pg
    now = datetime(2026, 9, 30, tzinfo=UTC)

    async def exercise() -> None:
        assert await _cache_get(pg, "tenant-a", "key", "entity:one") is None
        await _cache_put(
            pg,
            tenant_id="tenant-a",
            cache_key="key",
            target="entity:one",
            window_start=now,
            window_end=now,
            status="success",
            result_summary={"causal_links": 1},
        )
        assert (
            await _load_state_rows(
                pg,
                tenant_id="tenant-a",
                entity_ids=("one",),
                window_start=now,
                window_end=now,
                max_rows=30,
            )
            == ()
        )
        assert (
            await _load_embedding_rows(
                pg,
                tenant_id="tenant-a",
                entity_ids=("one",),
                window_start=now,
                window_end=now,
                max_rows=30,
            )
            == ()
        )
        assert (
            await _load_event_rows(
                pg,
                tenant_id="tenant-a",
                event_ids=("event-one",),
                window_start=now,
                window_end=now,
                max_rows=30,
            )
            == ()
        )

    asyncio.run(exercise())
    assert client.connection.statements == 5


def test_build_observation_window_keeps_states_embeddings_and_edges() -> None:
    """Builds one typed window without discarding multimodal graph evidence."""
    start = datetime(2026, 8, 24, tzinfo=UTC)
    window = _build_observation_window(
        window_start=start,
        window_end=start + timedelta(seconds=5),
        bucket_seconds=1.0,
        state_rows=(
            (
                start,
                "FacialExpressionShift",
                {"confidence": 0.91},
                "face-node",
                "face-event",
            ),
        ),
        embedding_rows=(
            (
                start,
                "face",
                [0.1, 0.2, 0.3],
                "face-node",
                {
                    "state_type": "FacialExpressionShift",
                    "event_id": "face-event",
                },
                "embedding-1",
            ),
        ),
        relationship_rows=(
            (
                "face-node",
                "text-node",
                "TRIGGERS",
                {"timestamp": (start + timedelta(seconds=2)).isoformat()},
            ),
        ),
    )

    assert len(window.observations) == 2
    assert window.observations[1].embeddings["face_embedding"] == (
        0.1,
        0.2,
        0.3,
    )
    assert window.relationships[0].relationship_type == "TRIGGERS"


@pytest.mark.parametrize(
    ("properties", "expected_second"),
    [
        ({"timestamp": datetime(2026, 8, 24, 0, 0, 2, tzinfo=UTC)}, 2),
        ({"observed_at": "2026-08-24T00:00:03"}, 3),
        ({"timestamp": "2026-08-24T00:00:04Z"}, 4),
        ({"timestamp": "2026-08-24T00:00:06Z"}, 0),
        ({"timestamp": "invalid"}, 0),
        ({}, 0),
    ],
)
def test_relationship_observation_uses_the_bounded_window(
    properties: dict[str, object], expected_second: int
) -> None:
    start = datetime(2026, 8, 24, tzinfo=UTC)
    window = _build_observation_window(
        window_start=start,
        window_end=start + timedelta(seconds=5),
        bucket_seconds=1.0,
        state_rows=(),
        embedding_rows=(),
        relationship_rows=(("face-node", "text-node", "TRIGGERS", properties),),
    )

    assert window.relationships[0].observed_at == start + timedelta(
        seconds=expected_second
    )


def test_causal_slice_uses_owned_limits_from_step_parameters() -> None:
    spec = build_slice_spec_from_step_params(
        {
            "target": "entity:face-node",
            "lookback": "30m",
            "bucket": "15m",
            "max_events": "10",
            "max_states": -2,
            "k_min": 2,
            "k_max": 1,
            "max_vertices": 7,
            "include_presence_links": False,
        }
    )

    assert spec.target == "entity:face-node"
    assert spec.lookback == timedelta(minutes=30)
    assert spec.bucket == "15m"
    assert spec.max_events == 10
    assert spec.max_states == 1
    assert (spec.k_min, spec.k_max, spec.max_vertices) == (2, 2, 7)
    assert not spec.include_presence_links


def test_causal_slice_defaults_bound_an_unconfigured_request() -> None:
    spec = build_slice_spec_from_step_params({})

    assert spec.lookback == timedelta(days=7)
    assert spec.bucket == "1h"
    assert (spec.max_events, spec.max_states) == (20_000, 20_000)
    assert (spec.k_min, spec.k_max, spec.max_vertices) == (1, 2, 500)
    assert spec.include_presence_links


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"lookback": 30}, "Causal lookback must be a duration string"),
        ({"max_states": [10]}, "Causal slice limits must be numeric"),
    ],
)
def test_causal_slice_rejects_malformed_limits(
    parameters: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        build_slice_spec_from_step_params(parameters)


def test_randomized_scalar_evidence_is_available_to_amarth() -> None:
    """Persists treatment and outcome as independent numerical features."""
    assert _numeric_properties(
        {
            "confidence": 0.99,
            "scalar_evidence": {"treatment": 1.0, "outcome": 6.5},
        }
    ) == {"confidence": 0.99, "treatment": 1.0, "outcome": 6.5}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("event", "signed_update", "expected_error"),
    [
        ("event-one", {}, None),
        ("wrong-event", {}, "scope changed"),
        ("event-one", {"event_time": "invalid"}, "time unavailable"),
        ("event-one", {"event_time": "2026-09-29T00:00:00Z"}, "time changed"),
        ("event-one", {"event_time": 1}, "time changed"),
        ("event-one", {"scalar_values": []}, "scalar observation unavailable"),
        ("event-one", {"scalar_names": [1]}, "scalar observation unavailable"),
        ("event-one", {"scalar_names": None}, "scalar observation unavailable"),
    ],
)
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_observation_uses_signed_values_only(
    event: str,
    signed_update: dict[str, object],
    expected_error: str | None,
) -> None:
    now = datetime(2026, 9, 30, tzinfo=UTC)
    signed: dict[str, object] = {
        "tenant_id": "tenant-a",
        "entity_id": "one",
        "event_id": "event-one",
        "state_type": "Trial",
        "event_time": now.astimezone(timezone(timedelta(hours=2))).isoformat(),
        "confidence": 0.95,
        "scalar_names": ["signal"],
        "scalar_values": [1.5],
        "display_label": "private",
        **signed_update,
    }

    class Cursor(_Cursor):
        async def fetchall(self) -> list[tuple[object, ...]]:
            return [
                (
                    now,
                    "Trial",
                    {
                        "confidence": 100.0,
                        "gol_state_symbol_key": "test::ObservationState",
                        "gol_state_id": "state-one",
                        "gol_state_value": signed,
                        "gol_state_receipt": "signed-provenance",
                    },
                    "one",
                    event,
                )
            ]

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            await super().execute(query, parameters)
            return Cursor()

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[None]]:
        (effect,) = effects
        assert tenant_id == "tenant-a"
        assert effect.receipt == "signed-provenance"
        assert effect.instance_id == "state-one"
        assert effect.proposal == signed
        assert effect.read_fields is not None
        assert "display_label" not in effect.read_fields
        yield (None,)

    client = _Client()
    client.connection = Connection()

    async def read() -> tuple[tuple[datetime, str, object, str, str], ...]:
        return await _load_state_rows(
            client.pg,
            tenant_id="tenant-a",
            entity_ids=("one",),
            window_start=now,
            window_end=now,
            max_rows=30,
        )

    with patch(
        "galadril_vision.causal.runner.protected_gol_effects",
        authorize,
        create=True,
    ):
        if expected_error is not None:
            with pytest.raises(GolDenied, match=expected_error):
                await read()
        else:
            assert await read() == (
                (
                    now,
                    "Trial",
                    {
                        "confidence": 0.95,
                        "scalar_evidence": {"signal": 1.5},
                    },
                    "one",
                    event,
                ),
            )


def test_root_estimates_do_not_publish_the_source_chain() -> None:
    from amarth.observations import CausalLink
    from galadril_vision.causal.runner import _root_estimates

    link = CausalLink(
        source_feature="private-source::signal",
        target_feature="root::outcome",
        confidence_score=0.9,
        time_lag_seconds=1.0,
        lag_steps=1,
        effect_size=2.0,
        stability=0.95,
        method="granger",
        source_node_ids=("private-source",),
        target_node_ids=("root",),
    )
    estimates = _root_estimates("root", (link,))
    assert len(estimates) == 1
    assert estimates[0]["effect_size"] == 2.0
    assert "private-source" not in str(estimates)
    assert _root_estimates("other", (link,)) == []


def test_causal_receipt_covers_statistics_without_opaque_nested_records() -> (
    None
):
    value = _causal_run_value(
        {
            "causal_links": 1,
            "root_estimates": [
                {
                    "effect_size": 2.0,
                    "confidence_score": 0.9,
                    "time_lag_seconds": 1.0,
                    "p_value": None,
                    "q_value": 0.05,
                    "stability": 0.95,
                    "supports_counterfactual": True,
                }
            ],
        }
    )
    assert value["causal_links"] == "1"
    assert value["effect_sizes"] == [2.0]
    assert value["p_values"] == [None]
    assert value["counterfactual_flags"] == [True]
    assert "root_estimates" not in value


def test_causal_cache_denial_performs_no_database_read_or_write() -> None:
    client = _Client()
    now = datetime(2026, 9, 30, tzinfo=UTC)

    async def denied() -> None:
        with pytest.raises(GolDenied):
            await _cache_get(client.pg, "tenant-a", "cache", "entity:one")
        with pytest.raises(GolDenied):
            await _cache_put(
                client.pg,
                tenant_id="tenant-a",
                cache_key="cache",
                target="entity:one",
                window_start=now,
                window_end=now,
                status="success",
                result_summary={},
            )

    asyncio.run(denied())
    assert client.connection.statements == 0


@asynccontextmanager
async def _unit_scope(**_kwargs: object) -> AsyncGenerator[str]:
    """Supplies a unit transport scope without claiming an authorization decision."""
    yield "unit-receipt"


@asynccontextmanager
async def _unit_effects(
    effects: Sequence[GolEffect], *, tenant_id: str | None = None
) -> AsyncGenerator[tuple[str | None, ...]]:
    assert tenant_id == "tenant-a"
    yield tuple("unit-receipt" for _ in effects)


def _unit_state_effect(*, tenant_id: str, **kwargs: object) -> GolEffect:
    assert tenant_id == "tenant-a"
    return GolEffect.model_validate({**kwargs, "target": "test::CausalRun"})


@pytest.fixture
def admitted_sql_transport() -> Iterator[None]:
    """Supply permits for tests that exercise the PostgreSQL boundary."""
    with (
        patch(
            "galadril_vision.causal.runner.protected_gol_state_effect",
            new=_unit_scope,
        ),
        patch("galadril_vision.causal.runner.active_gol_lease"),
        patch(
            "galadril_vision.causal.runner.scoped_instance_id", side_effect=str
        ),
        patch(
            "galadril_vision.causal.runner.make_gol_state_effect",
            new=_unit_state_effect,
        ),
        patch(
            "galadril_vision.causal.runner.protected_gol_effects",
            new=_unit_effects,
        ),
    ):
        yield


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_unsigned_causal_cache_hit_is_never_returned() -> None:
    """A row indexed under the correct tenant and target still needs a receipt."""
    client = _Client()
    with patch.object(
        _Cursor, "fetchone", return_value=({"status": "success"},)
    ):
        with pytest.raises(GolDenied, match="Causal evidence unavailable"):
            await _cache_get(client.pg, "tenant-a", "cache", "entity:one")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("target", "reason", "statements"),
    [("entity:one", "empty_slice", 3), ("other", "unsupported_target", 2)],
)
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_runner_records_skips_without_starting_analysis(
    target: str, reason: str, statements: int
) -> None:
    client = _Client()
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params(
            {"target": target, "k_min": 0, "k_max": 0}
        ),
        target_outcome="confidence",
    )

    with (
        patch(
            "galadril_vision.causal.runner.active_gol_lease",
            return_value=SimpleNamespace(generation_id="generation"),
        ),
        patch("galadril_vision.causal.runner.AmarthRouter") as router,
    ):
        result = await runner.run()

    assert result["status"] == "skipped"
    assert result["reason"] == reason
    assert client.connection.statements == statements
    router.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_runner_records_native_outcome(fails: bool) -> None:
    from amarth.observations import CausalLink

    upsert_link = AsyncMock()
    graph: GraphStore = Mock(spec=GraphStore, upsert_causal_link=upsert_link)
    runner = AmarthCausalRunner(
        pg=_Client().pg,
        graph=graph,
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params({"target": "entity:one"}),
        target_outcome="confidence",
    )

    async def graph_window(
        spec: CausalSliceSpec, entity_id: str, start: datetime, end: datetime
    ) -> tuple[object, ...]:
        assert spec.k_max == 2
        assert start < end
        states = ((end, "State", {"confidence": 0.9}, entity_id, "event"),)
        return (entity_id,), ("event",), states, (), (), ()

    link = CausalLink(
        source_feature="source",
        target_feature="target",
        confidence_score=0.9,
        time_lag_seconds=1.0,
        lag_steps=1,
        effect_size=2.0,
        stability=0.95,
        method="granger",
        source_node_ids=("one",),
        target_node_ids=("two",),
    )
    effect = SimpleNamespace(
        treatment="source", outcome="target", ate=2.5, refutation_passed=True
    )
    analyze = Mock(
        return_value={
            "causal_links": (link,),
            "causal_effects": (effect,),
            "metadata": {"samples_processed": 1, "counterfactual_ready": False},
        },
        side_effect=ValueError("private native detail") if fails else None,
    )
    cache_put = AsyncMock()
    with (
        patch.object(runner, "_graph_window", side_effect=graph_window),
        patch(
            "galadril_vision.causal.runner.active_gol_lease",
            return_value=SimpleNamespace(generation_id="generation"),
        ),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=SimpleNamespace(analyze_observation_window=analyze),
        ),
        patch("galadril_vision.causal.runner._cache_put", new=cache_put),
    ):
        if fails:
            with pytest.raises(
                CausalJobError, match="Causal analysis unavailable"
            ):
                await runner.run()
        else:
            assert (await runner.run())["status"] == "success"

    analyze.assert_called_once()
    cache_put.assert_awaited_once()
    assert cache_put.await_args is not None
    assert cache_put.await_args.kwargs["tenant_id"] == "tenant-a"
    expected_status = "failed" if fails else "success"
    assert cache_put.await_args.kwargs["status"] == expected_status
    if fails:
        upsert_link.assert_not_awaited()
        assert cache_put.await_args.kwargs["result_summary"] == {
            "error": "causal_analysis_failed"
        }
    else:
        upsert_link.assert_awaited_once()
        assert upsert_link.await_args is not None
        assert upsert_link.await_args.kwargs["tenant_id"] == "tenant-a"
        assert upsert_link.await_args.kwargs["source_feature"] == "source"
        assert upsert_link.await_args.kwargs["target_feature"] == "target"
        assert (
            upsert_link.await_args.kwargs["properties"][
                "average_treatment_effect"
            ]
            == 2.5
        )
        assert cache_put.await_args.kwargs["result_summary"] == {
            "root_estimates": [],
            "persisted_edges": 1,
            "causal_links": 1,
            "validated_effects": 1,
            "entity_scope_size": 1,
            "event_scope_size": 1,
            "observation_count": 1,
            "relationship_count": 0,
            "counterfactual_ready": False,
        }


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
