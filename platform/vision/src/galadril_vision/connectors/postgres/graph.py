"""Apache AGE and TimescaleDB data access interface."""

from __future__ import annotations

import re
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from typing import TYPE_CHECKING, LiteralString, cast

import orjson
from galadril_ontology import (
    GolEffect,
    make_gol_state_effect,
    protected_gol_effect,
    protected_gol_effects,
    protected_gol_state_effect,
    scoped_instance_id,
)
from psycopg import AsyncConnection, sql
from psycopg.rows import TupleRow
from pydantic import JsonValue, TypeAdapter, ValidationError
from structlog.stdlib import get_logger

from galadril_vision.common.eskg import (
    ONTOLOGY_KINDS,
    RELATION_ENDPOINTS,
    GraphNodeKind,
    eskg_write_effect,
    relation_endpoints,
)
from galadril_vision.common.exceptions import GraphOperationError
from galadril_vision.common.types import (
    EntityStateRecord,
    EventRecord,
    GraphEdge,
    GraphVertex,
    normalize_tenant_id,
    require_same_tenant,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from galadril_vision.common.config import PostgresConnectorConfig
    from galadril_vision.connectors.postgres.client import PostgresClient

logger = get_logger(__name__)

_SYSTEM_TENANT_ID = "galadril-system"
_CYPHER_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PROBABILITIES = TypeAdapter(list[tuple[str, float]])
_SCALAR_EVIDENCE = TypeAdapter(dict[str, int | float])


def _derived_state_payload(
    proposal: dict[str, JsonValue], receipt: str
) -> dict[str, JsonValue]:
    """Bind the exact derived state proposal to its durable receipt."""
    return {
        **proposal,
        "gol_value": proposal,
        "gol_receipt": receipt,
    }


def _cypher_identifier(value: str) -> LiteralString:
    """Validates alphanumeric formatting of a Cypher label or relationship identifier."""
    if not _CYPHER_IDENTIFIER_RE.fullmatch(value):
        raise GraphOperationError(
            "cypher_identifier",
            f"invalid Cypher identifier: {value!r}",
        )
    return cast(LiteralString, value)


def _cypher_set_clause(
    alias: str, properties: dict[str, JsonValue]
) -> tuple[sql.Composable, dict[str, JsonValue]]:
    """Builds a parameterized SET clause from raw dictionary properties."""
    assignments: list[sql.Composable] = []
    params: dict[str, JsonValue] = {}
    alias_sql = sql.SQL(_cypher_identifier(alias))

    for index, key in enumerate(sorted(properties)):
        param_name = cast(LiteralString, f"p_{index}")
        assignments.append(
            sql.SQL("{}.{} = ${}").format(
                alias_sql,
                sql.SQL(_cypher_identifier(key)),
                sql.SQL(param_name),
            )
        )
        params[param_name] = properties[key]

    if not assignments:
        return sql.SQL(""), params

    return sql.SQL("SET ") + sql.SQL(", ").join(assignments), params


@lru_cache(maxsize=64)
def _endpoint_predicate(
    source: str,
    target: str,
    pairs: tuple[tuple[GraphNodeKind, GraphNodeKind], ...],
) -> sql.Composable:
    """Uses only contract-owned literals when constraining AGE endpoint roles."""
    return sql.SQL(" OR ").join(
        sql.SQL(
            "(label({source}) = {left} AND label({target}) = {right})"
        ).format(
            source=sql.SQL(_cypher_identifier(source)),
            target=sql.SQL(_cypher_identifier(target)),
            left=sql.Literal(left.value),
            right=sql.Literal(right.value),
        )
        for left, right in pairs
    )


@lru_cache(maxsize=16)
def _relation_predicate(source: str, target: str, edge: str) -> sql.Composable:
    """Constrains reads to permitted directed structural triples."""
    return sql.SQL(" OR ").join(
        sql.SQL("(label({edge}) = {relation} AND ({endpoints}))").format(
            edge=sql.SQL(_cypher_identifier(edge)),
            relation=sql.Literal(relation),
            endpoints=_endpoint_predicate(source, target, pairs),
        )
        for relation, pairs in RELATION_ENDPOINTS.items()
    )


def _permitted_relations(
    values: tuple[str, ...] | list[str],
) -> tuple[str, ...]:
    """Validates filters before issuing any graph query."""
    try:
        for value in values:
            relation_endpoints(value)
    except ValueError as exc:
        raise GraphOperationError("graph_contract", str(exc)) from exc
    return tuple(dict.fromkeys(values))


def _check_cut(end: datetime, start: datetime | None = None) -> None:
    """Require absolute instants before asking PostgreSQL to compare clocks."""
    if end.utcoffset() is None or (
        start is not None
        and (
            start.utcoffset() is None
            or start.astimezone(UTC) > end.astimezone(UTC)
        )
    ):
        raise GraphOperationError("graph_contract", "invalid graph time bounds")


def _vertex_ids(rows: list[tuple[object, ...]]) -> Iterator[str]:
    """Preserve decoded PostgreSQL text verbatim, including literal quotes."""
    for row in rows:
        if row and isinstance(row[0], str) and row[0]:
            yield row[0]


# The first two bound values after the AGE parameters are the optional
# measurement floor and inclusive cutoff. Project only IDs, roles and clocks.
# Do not compare ISO strings in Cypher: equivalent instants can have different
# offsets. An explicit clock on an event or its link must be readable even if
# a different clock would admit the same path.
_PATH_CUT = sql.SQL("""
    AS paths(id agtype, left_kind agtype, left_time agtype, left_seen agtype,
             right_kind agtype, right_time agtype, right_seen agtype,
             link_time agtype, link_seen agtype)
    CROSS JOIN (VALUES (%s::timestamptz, %s::timestamptz)) AS bounds(lo, hi)
    CROSS JOIN LATERAL (
        SELECT ag_catalog.agtype_to_jsonb(left_kind) = '"Event"'::jsonb AS left_event,
               ag_catalog.agtype_to_jsonb(right_kind) = '"Event"'::jsonb AS right_event
    ) AS roles
    WHERE NOT EXISTS (
        SELECT 1
        FROM (VALUES
            (left_time, left_event, TRUE), (left_seen, left_event, FALSE),
            (right_time, right_event, TRUE), (right_seen, right_event, FALSE),
            (link_time, TRUE, FALSE), (link_seen, TRUE, FALSE)
        ) AS clocks(raw, applicable, event_clock)
        CROSS JOIN LATERAL (
            SELECT ag_catalog.agtype_to_jsonb(raw) #>> '{}' AS stamp
        ) AS decoded
        WHERE applicable AND CASE
            WHEN stamp IS NULL THEN event_clock
            WHEN regexp_replace(stamp, 'Z$', '+00:00') ~
                '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9]:[0-5][0-9]([.][0-9]{1,6})?[+-][0-9]{2}:[0-5][0-9]$'
                AND substr(stamp, 12, 2) < '24'
                AND pg_input_is_valid(stamp, 'timestamp with time zone')
            THEN stamp::timestamptz > hi OR
                 (event_clock AND lo IS NOT NULL AND stamp::timestamptz < lo)
            ELSE TRUE
        END
    )
""")


def _hop_projection(
    as_of: datetime | None,
) -> tuple[sql.SQL, sql.SQL, tuple[datetime | None, ...]]:
    """Pair the AGE projection with its SQL filter and matching bound values."""
    if as_of is None:
        return sql.SQL("n.id"), sql.SQL("AS (id agtype)"), ()
    _check_cut(as_of)
    projection = sql.SQL(
        "n.id, label(e), e.timestamp, e.observed_at, "
        "label(n), n.timestamp, n.observed_at, r.timestamp, r.observed_at"
    )
    return projection, _PATH_CUT, (None, as_of)


@dataclass(frozen=True, slots=True)
class CausalLinkWrite:
    """One exact graph effect and its tenant-scoped AGE keys."""

    tenant_id: str
    source_id: str
    target_id: str
    inference_id: str
    instance_id: str
    properties: dict[str, JsonValue]
    proposal: dict[str, JsonValue]

    def effect(self) -> GolEffect:
        """Describe this write for a live Gateway batch."""
        return make_gol_state_effect(
            operation="write",
            tenant_id=self.tenant_id,
            destination="eskg",
            purpose="causal_analysis",
            derived=True,
            instance_id=self.instance_id,
            proposal=self.proposal,
        )


def prepare_causal_link(
    source_feature: str,
    target_feature: str,
    properties: dict[str, JsonValue],
    tenant_id: str,
) -> CausalLinkWrite:
    """Describe a CAUSES write against the admitted derived-state contract."""
    inference_id = properties.get("inference_id")
    if not isinstance(inference_id, str) or not inference_id:
        raise GraphOperationError(
            "upsert_causal_link", "inference_id is required"
        )
    tenant = normalize_tenant_id(tenant_id)
    value: dict[str, JsonValue] = {
        **properties,
        "source_feature": source_feature,
        "target_feature": target_feature,
    }
    source_id = "causal-variable:" + sha256(source_feature.encode()).hexdigest()
    target_id = "causal-variable:" + sha256(target_feature.encode()).hexdigest()
    instance = scoped_instance_id(
        f"link:{inference_id}:{source_id}:{target_id}"
    )
    return CausalLinkWrite(
        tenant, source_id, target_id, inference_id, instance, properties, value
    )


class GraphStore:
    """Handles data mutations across graph entities and relational time-series hyper-tables."""

    def __init__(
        self, client: PostgresClient, config: PostgresConnectorConfig
    ) -> None:
        """Initializes the store.

        Args:
            client: The Postgres connection client.
            config: Connector settings configuration.
        """
        self._client = client
        self._config = config
        self._graph_name = config.graph_name

    async def initialize(self) -> None:
        """Verifies that the target backend graph namespace exists."""
        async with self._client.maintenance_connection() as conn:
            query = sql.SQL("""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM ag_catalog.ag_graph WHERE name = {graph_str}) THEN
                        PERFORM ag_catalog.create_graph({graph_str});
                    END IF;
                END $$;
            """).format(graph_str=sql.Literal(self._graph_name))
            await conn.execute(query)

        logger.info("eskg_store_initialized", graph=self._graph_name)

    def _vertex_params(self, vertex: GraphVertex) -> dict[str, JsonValue]:
        """Normalizes tenant constraints and properties for a graph vertex."""
        tenant_id = normalize_tenant_id(vertex.tenant_id)
        if not vertex.vertex_id:
            raise GraphOperationError("graph_contract", "vertex ID is required")
        try:
            kind = GraphNodeKind(vertex.label)
        except ValueError as exc:
            raise GraphOperationError(
                "graph_contract", "unsupported structural kind"
            ) from exc
        props = vertex.properties.copy()
        if "ontology_ref" in props:
            raise GraphOperationError(
                "graph_contract", "ontology_ref requires a typed reference"
            )
        if vertex.ontology_ref is not None:
            reference = vertex.ontology_ref
            require_same_tenant(tenant_id, reference.tenant_id)
            if ONTOLOGY_KINDS.get(kind) != reference.symbol_kind:
                raise GraphOperationError(
                    "graph_contract", "ontology resource kind is incompatible"
                )
            props["ontology_ref"] = reference.model_dump(mode="json")
        if "tenant_id" in props:
            require_same_tenant(tenant_id, props["tenant_id"])
        props["tenant_id"] = tenant_id
        props["id"] = vertex.vertex_id
        return props

    @staticmethod
    def _edge_params(edge: GraphEdge) -> dict[str, JsonValue]:
        """Normalizes tenant constraints and properties for a graph edge."""
        tenant_id = normalize_tenant_id(edge.tenant_id)
        props = edge.properties.copy()
        if "tenant_id" in props:
            require_same_tenant(tenant_id, props["tenant_id"])
        props["tenant_id"] = tenant_id
        props["source_id"] = edge.source_vertex_id
        props["target_id"] = edge.target_vertex_id
        return props

    @classmethod
    def edge_write_effect(cls, edge: GraphEdge, target: str) -> GolEffect:
        """Binds the relationship type and both endpoints to the admitted ID."""
        return eskg_write_effect(
            target,
            f"edge:{edge.source_vertex_id}:{edge.edge_type}:{edge.target_vertex_id}",
            {**cls._edge_params(edge), "edge_type": edge.edge_type},
        )

    @staticmethod
    def state_write_effect(state: EntityStateRecord, target: str) -> GolEffect:
        """Separates numeric series and their labels without dropping any values."""
        value = state.state_value.copy()
        if {
            "scalar_names",
            "scalar_values",
            "resolution_labels",
            "resolution_scores",
            "display_label",
        } & value.keys():
            raise GraphOperationError(
                "graph_contract", "Conflicting state projection fields"
            )
        for key, expected in {
            "tenant_id": state.tenant_id,
            "entity_id": state.entity_id,
            "event_id": state.event_id,
            "state_type": state.state_type,
            "event_time": state.event_time.isoformat(),
        }.items():
            if key in value and value[key] != expected:
                raise GraphOperationError(
                    "graph_contract", "Conflicting state provenance"
                )
        try:
            if "scalar_evidence" in value:
                evidence = _SCALAR_EVIDENCE.validate_python(
                    value.pop("scalar_evidence")
                )
                value["scalar_names"] = list(evidence)
                value["scalar_values"] = list(evidence.values())
            if "resolution_probabilities" in value:
                probabilities = _PROBABILITIES.validate_python(
                    value.pop("resolution_probabilities")
                )
                value["resolution_labels"] = [name for name, _ in probabilities]
                value["resolution_scores"] = [
                    score for _, score in probabilities
                ]
        except ValidationError:
            raise GraphOperationError(
                "graph_contract", "Invalid numeric evidence"
            ) from None
        if "label" in value:
            value["display_label"] = value.pop("label")
        return eskg_write_effect(
            target,
            f"state:{state.entity_id}:{state.event_id}:{state.state_type}:{state.event_time.isoformat()}",
            {
                **value,
                "entity_id": state.entity_id,
                "event_id": state.event_id,
                "state_type": state.state_type,
                "event_time": state.event_time.isoformat(),
                "tenant_id": state.tenant_id,
            },
        )

    def _vertex_scope(
        self, vertex: GraphVertex, props: dict[str, JsonValue]
    ) -> AbstractAsyncContextManager[str | None]:
        """Business writes retain their exact admitted target and proposal."""
        if vertex.ontology_ref is not None:
            value = props.get("gol_value")
            if not isinstance(value, dict):
                raise GraphOperationError(
                    "graph_contract", "GOL proposal unavailable"
                )
            return protected_gol_effect(
                operation="write",
                target=vertex.ontology_ref.symbol_key,
                tenant_id=vertex.tenant_id,
                destination="eskg",
                purpose="persistence",
                instance_id=vertex.vertex_id,
                proposal=value,
            )
        return protected_gol_state_effect(
            operation="write",
            tenant_id=vertex.tenant_id,
            destination="eskg",
            purpose="persistence",
            derived=True,
            instance_id=vertex.vertex_id,
            proposal=props,
        )

    def _state_scope(
        self, state: EntityStateRecord
    ) -> AbstractAsyncContextManager[str | None]:
        """State publication keeps the same explicit derived contract at each layer."""
        return protected_gol_state_effect(
            operation="write",
            tenant_id=state.tenant_id,
            destination="eskg",
            purpose="persistence",
            derived=True,
            instance_id=f"state:{state.entity_id}:{state.event_id}:{state.state_type}",
            proposal=state.state_value,
        )

    async def ensure_vertex_on_connection(
        self, conn: AsyncConnection[TupleRow], vertex: GraphVertex
    ) -> None:
        """Publish a vertex under the caller's tenant transaction and live permit.

        The transaction lock serializes changes to one tenant-scoped vertex
        across structural labels. A replay may update properties while keeping
        the vertex kind and any typed business provenance identical.

        Raises:
            GraphOperationError: If the receipt, existing identity, or AGE
                mutation does not satisfy the vertex contract.
        """
        props = self._vertex_params(vertex)
        async with self._vertex_scope(vertex, props) as receipt:
            if not receipt:
                raise GraphOperationError(
                    "graph_contract", "GOL receipt unavailable"
                )
            props["gol_receipt"] = receipt
            # AGE has no uniqueness constraint spanning vertex labels. Serialize
            # identity checks so concurrent producers cannot change a vertex's role.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended("
                "jsonb_build_array(%s::text, %s::text, %s::text)::text, 0))",
                (self._graph_name, props["tenant_id"], vertex.vertex_id),
            )
            lookup = sql.SQL("""
                SELECT ag_catalog.agtype_to_jsonb(kind),
                       ag_catalog.agtype_to_jsonb(ontology_ref),
                       ag_catalog.agtype_to_jsonb(gol_value)
                FROM cypher({graph}, $$
                    MATCH (v {{tenant_id: $tenant_id, id: $id}})
                    RETURN label(v), v.ontology_ref, v.gol_value
                    LIMIT 2
                $$, %s::agtype) AS (kind agtype, ontology_ref agtype, gol_value agtype)
            """).format(graph=sql.Literal(self._graph_name))
            existing = await conn.execute(
                lookup,
                (
                    orjson.dumps(
                        {
                            "tenant_id": props["tenant_id"],
                            "id": vertex.vertex_id,
                        }
                    ).decode(),
                ),
            )
            rows = await existing.fetchall()
            row = next(iter(rows), None)
            if len(rows) > 1 or (
                row is not None
                and (
                    len(row) != 3
                    or row[0] != vertex.label
                    or (
                        (row[1] is not None or vertex.ontology_ref is not None)
                        and (
                            row[1] != props.get("ontology_ref")
                            or row[2] != props.get("gol_value")
                        )
                    )
                )
            ):
                logger.warning(
                    "eskg_vertex_rejected", reason="identity_contract_conflict"
                )
                raise GraphOperationError(
                    "graph_contract",
                    "vertex kind or ontology revision conflict",
                )
            set_clause, set_params = _cypher_set_clause("v", props)
            params = {
                "tenant_id": props["tenant_id"],
                "id": props["id"],
                **set_params,
            }
            query = sql.SQL("""
            SELECT * FROM cypher({graph}, $$
                MERGE (v:{label} {{tenant_id: $tenant_id, id: $id}})
                {set_clause}
                RETURN v
            $$, %s::agtype) AS (v agtype)
            """).format(
                graph=sql.Literal(self._graph_name),
                label=sql.SQL(_cypher_identifier(vertex.label)),
                set_clause=set_clause,
            )
            cursor = await conn.execute(query, (orjson.dumps(params).decode(),))
            if await cursor.fetchone() is None:
                raise GraphOperationError(
                    "graph_contract",
                    "vertex kind or ontology revision conflict",
                )

    async def ensure_vertex(self, vertex: GraphVertex) -> None:
        """Inserts or updates a vertex within a new transaction.

        Raises:
            GraphOperationError: If the execution fails.
        """
        async with self._vertex_scope(vertex, self._vertex_params(vertex)):
            try:
                async with self._client.tenant_connection(
                    vertex.tenant_id
                ) as conn:
                    async with conn.transaction():
                        await self.ensure_vertex_on_connection(conn, vertex)
            except Exception as exc:
                raise GraphOperationError("ensure_vertex", str(exc)) from exc

    async def create_edge_on_connection(
        self,
        conn: AsyncConnection[TupleRow],
        edge: GraphEdge,
        *,
        gol_target: str | None = None,
    ) -> None:
        """Creates or updates a graph edge using an open connection transaction block."""
        props = self._edge_params(edge)
        effect = (
            self.edge_write_effect(edge, gol_target) if gol_target else None
        )
        scope = (
            protected_gol_effect(
                operation="write",
                target=effect.target,
                tenant_id=edge.tenant_id,
                destination=effect.destination,
                purpose=effect.purpose,
                instance_id=effect.instance_id,
                proposal=effect.proposal,
            )
            if effect is not None
            else protected_gol_state_effect(
                operation="write",
                tenant_id=edge.tenant_id,
                destination="eskg",
                purpose="persistence",
                derived=True,
                instance_id=f"edge:{edge.source_vertex_id}:{edge.edge_type}:{edge.target_vertex_id}",
                proposal=props,
            )
        )
        async with scope as receipt:
            try:
                pairs = relation_endpoints(edge.edge_type)
            except ValueError as exc:
                raise GraphOperationError("graph_contract", str(exc)) from exc
            edge_props = {
                key: value
                for key, value in props.items()
                if key not in {"source_id", "target_id"}
            }
            if effect is not None:
                if not receipt:
                    raise GraphOperationError(
                        "graph_contract", "GOL edge receipt unavailable"
                    )
                edge_props.update(
                    edge_type=edge.edge_type,
                    gol_symbol_key=effect.target,
                    gol_value=effect.proposal,
                    gol_receipt=receipt,
                )
            set_clause, set_params = _cypher_set_clause("r", edge_props)
            params = {
                "tenant_id": props["tenant_id"],
                "source_id": props["source_id"],
                "target_id": props["target_id"],
                **set_params,
            }
            query = sql.SQL("""
            SELECT * FROM cypher({graph}, $$
                MATCH (a {{tenant_id: $tenant_id, id: $source_id}})
                MATCH (b {{tenant_id: $tenant_id, id: $target_id}})
                WHERE {endpoints}
                MERGE (a)-[r:{edge_type}]->(b)
                {set_clause}
                RETURN r
            $$, %s::agtype) AS (r agtype)
            """).format(
                graph=sql.Literal(self._graph_name),
                edge_type=sql.SQL(_cypher_identifier(edge.edge_type)),
                set_clause=set_clause,
                endpoints=_endpoint_predicate("a", "b", pairs),
            )
            cursor = await conn.execute(query, (orjson.dumps(params).decode(),))
            if await cursor.fetchone() is None:
                raise GraphOperationError(
                    "graph_contract",
                    "missing or incompatible relation endpoints",
                )

    async def create_edge(self, edge: GraphEdge) -> None:
        """Creates or updates a graph edge within a new transaction.

        Raises:
            GraphOperationError: If the execution fails.
        """
        async with protected_gol_state_effect(
            operation="write",
            tenant_id=edge.tenant_id,
            destination="eskg",
            purpose="persistence",
            derived=True,
            instance_id=f"edge:{edge.source_vertex_id}:{edge.edge_type}:{edge.target_vertex_id}",
            proposal=self._edge_params(edge),
        ):
            try:
                async with self._client.tenant_connection(
                    edge.tenant_id
                ) as conn:
                    async with conn.transaction():
                        await self.create_edge_on_connection(conn, edge)
            except Exception as exc:
                raise GraphOperationError("create_edge", str(exc)) from exc

    async def ensure_metric(self, metric_id: str, tenant_id: str) -> None:
        """Upserts a core system metric tracking vertex."""
        await self.ensure_vertex(
            GraphVertex(
                vertex_id=metric_id,
                label="Metric",
                tenant_id=tenant_id,
                properties={"name": metric_id},
            )
        )

    async def upsert_metric_influence(
        self,
        source_metric: str,
        target_metric: str,
        properties: dict[str, JsonValue],
        tenant_id: str,
    ) -> None:
        """Upserts tracking vertices and connects them with an influence edge relationship."""
        await self.ensure_metric(source_metric, tenant_id)
        await self.ensure_metric(target_metric, tenant_id)
        await self.create_edge(
            GraphEdge(
                source_vertex_id=source_metric,
                target_vertex_id=target_metric,
                edge_type="METRIC_INFLUENCE",
                tenant_id=tenant_id,
                properties=properties,
            )
        )

    async def upsert_causal_link(
        self,
        source_feature: str,
        target_feature: str,
        properties: dict[str, JsonValue],
        tenant_id: str,
    ) -> None:
        """Atomically versions one first-class CAUSES relationship and its variables."""
        link = prepare_causal_link(
            source_feature, target_feature, properties, tenant_id
        )
        async with protected_gol_state_effect(
            operation="write",
            tenant_id=link.tenant_id,
            destination="eskg",
            purpose="causal_analysis",
            derived=True,
            instance_id=link.instance_id,
            proposal=link.proposal,
        ) as receipt:
            try:
                async with self._client.tenant_connection(
                    link.tenant_id
                ) as conn:
                    await self.write_causal_links(
                        conn, link.tenant_id, ((link, receipt),)
                    )
            except Exception as exc:
                raise GraphOperationError(
                    "upsert_causal_link", str(exc)
                ) from exc

    async def write_causal_links(
        self,
        conn: AsyncConnection[TupleRow],
        tenant_id: str,
        links: tuple[tuple[CausalLinkWrite, str | None], ...],
    ) -> None:
        """Write graph effects using the caller's tenant transaction and permit.

        The caller owns commit, rollback and the live Gateway permit covering
        every receipt. A tenant lock covers variables shared across analyses.
        """
        tenant = normalize_tenant_id(tenant_id)
        if any(
            link.tenant_id != tenant or not receipt for link, receipt in links
        ):
            raise GraphOperationError(
                "upsert_causal_link", "GOL receipt or tenant scope unavailable"
            )
        if not links:
            return

        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "'causal-variables:' || %s, 0))",
            (tenant,),
        )
        for link, receipt in links:
            await self._write_causal_link(conn, link, receipt)

    async def _write_causal_link(
        self,
        conn: AsyncConnection[TupleRow],
        link: CausalLinkWrite,
        receipt: str | None,
    ) -> None:
        if not receipt:
            raise GraphOperationError(
                "upsert_causal_link", "GOL receipt unavailable"
            )
        properties: dict[str, JsonValue] = {
            **link.properties,
            "gol_value": link.proposal,
            "gol_receipt": receipt,
            "gol_id": link.instance_id,
        }
        set_clause, set_params = _cypher_set_clause("r", properties)
        params = {
            "tenant_id": link.tenant_id,
            "source_id": link.source_id,
            "target_id": link.target_id,
            "source_name": link.proposal["source_feature"],
            "target_name": link.proposal["target_feature"],
            "inference_id": link.inference_id,
            **set_params,
        }
        query = sql.SQL("""
        SELECT * FROM cypher({graph}, $$
            MERGE (a:CausalVariable {{tenant_id: $tenant_id, id: $source_id}})
            SET a.name = $source_name
            MERGE (b:CausalVariable {{tenant_id: $tenant_id, id: $target_id}})
            SET b.name = $target_name
            MERGE (a)-[r:CAUSES {{
                tenant_id: $tenant_id,
                inference_id: $inference_id
            }}]->(b)
            {set_clause}
            RETURN r
        $$, %s::agtype) AS (r agtype)
        """).format(
            graph=sql.Literal(self._graph_name),
            set_clause=set_clause,
        )
        await conn.execute(query, (orjson.dumps(params).decode(),))

    async def get_relationship_observations(
        self,
        vertex_ids: list[str],
        relationship_types: tuple[str, ...],
        tenant_id: str,
    ) -> tuple[tuple[str, str, str, dict[str, JsonValue]], ...]:
        """Loads structural evidence and derived edges as causal observation features."""
        async with protected_gol_state_effect(
            operation="read",
            tenant_id=tenant_id,
            destination="causal_state",
            purpose="causal_analysis",
        ):
            if not vertex_ids or not relationship_types:
                return ()
            tenant_id_val = normalize_tenant_id(tenant_id)
            permitted = _permitted_relations(relationship_types)
            params = orjson.dumps(
                {
                    "tenant_id": tenant_id_val,
                    "vertex_ids": vertex_ids,
                    "relationship_types": permitted,
                }
            ).decode()
            query = sql.SQL("""
            SELECT ag_catalog.agtype_to_jsonb(source_id) #>> '{{}}',
                   ag_catalog.agtype_to_jsonb(target_id) #>> '{{}}',
                   ag_catalog.agtype_to_jsonb(relationship_type) #>> '{{}}',
                   properties
            FROM cypher({graph}, $$
                MATCH (a)-[r]->(b)
                WHERE a.tenant_id = $tenant_id
                  AND b.tenant_id = $tenant_id
                  AND a.id IN $vertex_ids
                  AND b.id IN $vertex_ids
                  AND r.tenant_id = $tenant_id
                  AND label(r) IN $relationship_types
                  AND ({contract})
                RETURN a.id, b.id, label(r), properties(r)
            $$, %s::agtype) AS (
                source_id agtype,
                target_id agtype,
                relationship_type agtype,
                properties agtype
            )
            """).format(
                graph=sql.Literal(self._graph_name),
                contract=_relation_predicate("a", "b", "r"),
            )

            try:
                async with self._client.tenant_connection(
                    tenant_id_val
                ) as conn:
                    async with conn.cursor() as cursor:
                        await cursor.execute(query, (params,))
                        rows = await cursor.fetchall()
            except Exception as exc:
                raise GraphOperationError(
                    "get_relationship_observations", str(exc)
                ) from exc

            observations: list[tuple[str, str, str, dict[str, JsonValue]]] = []
            for row in cast("list[tuple[JsonValue, ...]]", rows):
                if not row or len(row) < 4:
                    continue
                raw_properties = row[3]
                if isinstance(raw_properties, dict):
                    properties = raw_properties
                elif isinstance(raw_properties, str):
                    try:
                        decoded = cast(JsonValue, orjson.loads(raw_properties))
                        properties = (
                            decoded if isinstance(decoded, dict) else {}
                        )
                    except orjson.JSONDecodeError:
                        properties = {}
                else:
                    properties = {}
                observations.append(
                    (
                        str(row[0]),
                        str(row[1]),
                        str(row[2]),
                        properties,
                    )
                )
            return tuple(observations)

    async def get_entity_k_hop_neighbors(
        self,
        entity_id: str,
        k_min: int,
        k_max: int,
        max_vertices: int,
        relationship_types: list[str],
        tenant_id: str,
        *,
        as_of: datetime | None = None,
    ) -> list[str]:
        """Finds tenant-scoped neighbors with a bounded breadth-first traversal.

        Args:
            entity_id: Source node identifier.
            k_min: Minimum hop depth limit.
            k_max: Maximum hop depth limit.
            max_vertices: Maximum number of returned neighbors across all hops.
                Hops below `k_min` may each expand up to this limit.
            relationship_types: Permitted relationship names to traverse.
            tenant_id: Tenant context filtering identifier.
            as_of: Inclusive upper bound for event pivots and explicit clocks.
                An older pivot can still supply context. Absence requests the
                current structural graph, without historical guarantees.

        Returns:
            Unique neighbor IDs ordered by hop, then by ID using the PostgreSQL
            C collation.

        Raises:
            GraphOperationError: If the bounds or relationship types are invalid,
                or the traversal query fails.
        """
        async with protected_gol_state_effect(
            operation="read",
            tenant_id=tenant_id,
            destination="causal_state",
            purpose="causal_analysis",
        ):
            if not relationship_types:
                return []

            permitted = _permitted_relations(relationship_types)
            k_min_val, k_max_val = int(k_min), int(k_max)
            max_vertices_val = int(max_vertices)
            if k_min_val < 1 or k_max_val < k_min_val or max_vertices_val < 1:
                raise GraphOperationError(
                    "get_entity_k_hop_neighbors", "invalid traversal bounds"
                )
            tenant_id_val = normalize_tenant_id(tenant_id)
            projection, path_filter, bounds = _hop_projection(as_of)
            try:
                async with self._client.tenant_connection(
                    tenant_id_val
                ) as conn:
                    # AGE cannot alternate relationship labels in a variable-length pattern.
                    query = sql.SQL("""
                          SELECT DISTINCT (ag_catalog.agtype_to_jsonb(id) #>> '{{}}')
                              COLLATE "C" AS vertex_id
                          FROM cypher({graph}, $$
                              MATCH (e)-[r]->(n)
                              WHERE e.tenant_id = $tenant_id
                                AND e.id IN $frontier_ids
                                AND n.tenant_id = $tenant_id
                                AND label(r) IN $relationship_types
                                AND r.tenant_id = $tenant_id
                                AND ({contract})
                                AND NOT (n.id IN $seen_ids)
                              RETURN {projection}
                              UNION ALL
                              MATCH (n)-[r]->(e)
                              WHERE e.tenant_id = $tenant_id
                                AND e.id IN $frontier_ids
                                AND n.tenant_id = $tenant_id
                                AND r.tenant_id = $tenant_id
                                AND label(r) IN $relationship_types
                                AND ({reverse_contract})
                                AND NOT (n.id IN $seen_ids)
                              RETURN {projection}
                          $$, %s::agtype) {path_filter}
                          ORDER BY vertex_id
                          LIMIT %s
                    """).format(
                        graph=sql.Literal(self._graph_name),
                        projection=projection,
                        path_filter=path_filter,
                        contract=_relation_predicate("e", "n", "r"),
                        reverse_contract=_relation_predicate("n", "e", "r"),
                    )
                    seen = {entity_id}
                    visited_ids = [entity_id]
                    frontier = [entity_id]
                    out: list[str] = []
                    async with conn.cursor() as cur:
                        for depth in range(1, k_max_val + 1):
                            remaining = max_vertices_val - len(out)
                            if not frontier or remaining == 0:
                                break
                            params = orjson.dumps(
                                {
                                    "tenant_id": tenant_id_val,
                                    "frontier_ids": frontier,
                                    "seen_ids": visited_ids,
                                    "relationship_types": permitted,
                                }
                            ).decode()
                            await cur.execute(
                                query, (params, *bounds, remaining)
                            )
                            rows: list[
                                tuple[object, ...]
                            ] = await cur.fetchall()
                            next_frontier: list[str] = []
                            for node_id in _vertex_ids(rows):
                                if node_id in seen:
                                    continue
                                seen.add(node_id)
                                visited_ids.append(node_id)
                                next_frontier.append(node_id)
                            if depth >= k_min_val:
                                out.extend(next_frontier)
                            frontier = next_frontier
            except Exception as exc:
                raise GraphOperationError(
                    "get_entity_k_hop_neighbors", str(exc)
                ) from exc

            return out

    async def get_event_ids_for_entities(
        self,
        entity_ids: list[str],
        window_start: datetime,
        window_end: datetime,
        max_events: int,
        relationship_types: tuple[str, ...],
        tenant_id: str,
    ) -> list[str]:
        """Retrieves linked event IDs matching specified time-window parameters.

        Args:
            entity_ids: Base target entities to search from.
            window_start: Lower bound timestamp filter.
            window_end: Upper bound timestamp filter.
            max_events: Maximum number of events to select.
            relationship_types: Edge filters linking entities to events.
            tenant_id: Tenant context filtering identifier.

        Returns:
            Matching event IDs in C collation order. Event times must be
            inside the closed interval. Later evidence cannot fill a slot.

        Raises:
            GraphOperationError: If the query execution fails.
        """
        async with protected_gol_state_effect(
            operation="read",
            tenant_id=tenant_id,
            destination="causal_state",
            purpose="causal_analysis",
        ):
            if not entity_ids or not relationship_types:
                return []

            permitted = _permitted_relations(relationship_types)
            max_events_val = int(max_events)
            if max_events_val < 1:
                raise GraphOperationError(
                    "get_event_ids_for_entities", "invalid event limit"
                )
            _check_cut(window_end, window_start)
            tenant_id_val = normalize_tenant_id(tenant_id)
            params = orjson.dumps(
                {
                    "entity_ids": entity_ids,
                    "tenant_id": tenant_id_val,
                    "relationship_types": permitted,
                }
            ).decode()

            try:
                async with self._client.tenant_connection(
                    tenant_id_val
                ) as conn:
                    query = sql.SQL("""
                          SELECT DISTINCT (ag_catalog.agtype_to_jsonb(id) #>> '{{}}')
                              COLLATE "C" AS event_id
                          FROM cypher({graph_name}, $$
                              UNWIND $entity_ids AS eid
                              MATCH (ent:Entity {{tenant_id: $tenant_id, id: eid}})-[r]->(ev:Event)
                              WHERE exists(ev.timestamp)
                                AND ev.tenant_id = $tenant_id
                                AND label(r) IN $relationship_types
                                AND r.tenant_id = $tenant_id
                                AND ({contract})
                            RETURN {projection}
                            UNION ALL
                              UNWIND $entity_ids AS eid
                              MATCH (ev:Event)-[r]->(ent:Entity {{tenant_id: $tenant_id, id: eid}})
                              WHERE ev.tenant_id = $tenant_id
                                AND r.tenant_id = $tenant_id
                                AND label(r) IN $relationship_types
                                AND ({reverse_contract})
                              RETURN {projection}
                        $$, %s::agtype) {path_filter}
                        ORDER BY event_id
                        LIMIT {max_events}
                    """).format(
                        graph_name=sql.Literal(self._graph_name),
                        projection=sql.SQL(
                            "ev.id, label(ent), ent.timestamp, ent.observed_at, "
                            "label(ev), ev.timestamp, ev.observed_at, r.timestamp, r.observed_at"
                        ),
                        path_filter=_PATH_CUT,
                        max_events=sql.Literal(max_events_val),
                        contract=_relation_predicate("ent", "ev", "r"),
                        reverse_contract=_relation_predicate("ev", "ent", "r"),
                    )
                    async with conn.cursor() as cur:
                        await cur.execute(
                            query, (params, window_start, window_end)
                        )
                        rows: list[tuple[object, ...]] = await cur.fetchall()
            except Exception as exc:
                raise GraphOperationError(
                    "get_event_ids_for_entities", str(exc)
                ) from exc

            return list(_vertex_ids(rows))

    async def insert_event_on_connection(
        self, conn: AsyncConnection[TupleRow], event: EventRecord
    ) -> None:
        """Inserts an event vertex and log table record using an active connection transaction."""
        tenant_id = normalize_tenant_id(event.tenant_id)
        vertex = GraphVertex(
            event.event_id,
            GraphNodeKind.EVENT,
            tenant_id,
            event.properties,
            event.ontology_ref,
        )
        async with self._vertex_scope(vertex, self._vertex_params(vertex)):
            props = event.properties.copy()
            if "tenant_id" in props:
                require_same_tenant(tenant_id, props["tenant_id"])
            props["tenant_id"] = tenant_id
            props["timestamp"] = event.timestamp.isoformat()
            props["event_type"] = event.event_type.value
            if event.location_coords:
                location: list[JsonValue] = list(event.location_coords)
                props["location"] = location

            await self.ensure_vertex_on_connection(
                conn,
                GraphVertex(
                    vertex_id=event.event_id,
                    label=GraphNodeKind.EVENT,
                    tenant_id=tenant_id,
                    properties=props,
                    ontology_ref=event.ontology_ref,
                ),
            )

            query = sql.SQL("""
                INSERT INTO eskg_events (
                    tenant_id, event_id, event_type, event_time, properties
                )
                VALUES (%s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (tenant_id, event_id, event_time) DO NOTHING
            """)
            await conn.execute(
                query,
                (
                    tenant_id,
                    event.event_id,
                    event.event_type.value,
                    event.timestamp,
                    orjson.dumps(props).decode(),
                ),
            )

    async def insert_event(self, event: EventRecord) -> None:
        """Inserts an event vertex and log table record inside a new transaction.

        Raises:
            GraphOperationError: If the insertions fail.
        """
        vertex = GraphVertex(
            event.event_id,
            GraphNodeKind.EVENT,
            event.tenant_id,
            event.properties,
            event.ontology_ref,
        )
        async with self._vertex_scope(vertex, self._vertex_params(vertex)):
            try:
                async with self._client.tenant_connection(
                    event.tenant_id
                ) as conn:
                    async with conn.transaction():
                        await self.insert_event_on_connection(conn, event)
            except Exception as exc:
                raise GraphOperationError("insert_event", str(exc)) from exc

            logger.debug(
                "event_inserted",
                tenant_id=event.tenant_id,
                event_id=event.event_id,
                type=event.event_type,
            )

    async def link_entity_to_event(
        self,
        entity_id: str,
        event_id: str,
        tenant_id: str,
        role: str = "DERIVED_FROM",
        properties: dict[str, JsonValue] | None = None,
    ) -> None:
        """Creates a directional edge connecting an entity vertex to an event vertex."""
        await self.create_edge(
            GraphEdge(
                source_vertex_id=entity_id,
                target_vertex_id=event_id,
                edge_type=role,
                tenant_id=tenant_id,
                properties=properties or {},
            )
        )

    async def upsert_entity_observation_on_connection(
        self,
        conn: AsyncConnection[TupleRow],
        *,
        vertex: GraphVertex,
        event: EventRecord,
        edge_type: str,
        state_type: str,
        state_value: dict[str, JsonValue],
    ) -> None:
        """Saves a composite entity state alteration tuple using an active transaction connection."""
        tenant_id = require_same_tenant(vertex.tenant_id, event.tenant_id)
        await self.insert_event_on_connection(conn, event)
        await self.ensure_vertex_on_connection(conn, vertex)
        await self.create_edge_on_connection(
            conn,
            GraphEdge(
                source_vertex_id=vertex.vertex_id,
                target_vertex_id=event.event_id,
                edge_type=edge_type,
                tenant_id=tenant_id,
                properties={"state_type": state_type},
            ),
        )
        await self.insert_entity_state_on_connection(
            conn,
            EntityStateRecord(
                entity_id=vertex.vertex_id,
                event_id=event.event_id,
                state_type=state_type,
                state_value=state_value,
                event_time=event.timestamp,
                tenant_id=tenant_id,
            ),
        )

    async def insert_entity_state_on_connection(
        self, conn: AsyncConnection[TupleRow], state: EntityStateRecord
    ) -> None:
        """Appends a structured state record into a hyper-table using an active transaction connection."""
        tenant_id = normalize_tenant_id(state.tenant_id)
        async with self._state_scope(state) as receipt:
            if not receipt:
                raise GraphOperationError(
                    "graph_contract", "GOL receipt unavailable"
                )
            state_json = orjson.dumps(
                _derived_state_payload(state.state_value, receipt)
            ).decode()

            geom_wkt = None
            if "lat" in state.state_value and "lon" in state.state_value:
                geom_wkt = f"SRID=4326;POINT({state.state_value['lon']} {state.state_value['lat']})"

            query = sql.SQL("""
                INSERT INTO entity_states (
                    entity_id, event_id, state_type, state_value, geom, event_time,
                    tenant_id
                )
                VALUES (%s, %s, %s, %s::jsonb, ST_GeomFromEWKT(%s), %s, %s)
            """)
            await conn.execute(
                query,
                (
                    state.entity_id,
                    state.event_id,
                    state.state_type,
                    state_json,
                    geom_wkt,
                    state.event_time,
                    tenant_id,
                ),
            )

    async def insert_entity_state(self, state: EntityStateRecord) -> None:
        """Appends a single structured state snapshot into a database hyper-table."""
        async with self._state_scope(state):
            async with self._client.tenant_connection(state.tenant_id) as conn:
                async with conn.transaction():
                    await self.insert_entity_state_on_connection(conn, state)
            logger.debug(
                "entity_state_inserted",
                tenant_id=state.tenant_id,
                entity_id=state.entity_id,
                state_type=state.state_type,
            )

    async def insert_entity_states_batch_on_connection(
        self,
        conn: AsyncConnection[TupleRow],
        states: list[EntityStateRecord],
        *,
        expected_tenant_id: str,
        gol_target: str | None = None,
        preserve_observation: bool = False,
        business_values: list[tuple[dict[str, JsonValue], str]] | None = None,
    ) -> None:
        """Appends states and their GOL receipts within an open transaction.

        Args:
            conn: Connection bound to the tenant transaction by the caller.
            states: Ordered batch of states from the same tenant.
            expected_tenant_id: Tenant bound to the caller's transaction.
            gol_target: Optional symbol that authorizes a distinct state value.
            preserve_observation: A profiled vector may share its original signed
                observation with another indexing branch for the same entity.
            business_values: Entity proposals and receipts aligned with states
                when a separate state symbol is configured.

        Raises:
            ValueError: A state belongs to a different tenant.
            GolDenied: The batch cannot be authorized by the active GOL scope.
            GraphOperationError: Required state provenance is unavailable.
        """
        if not states:
            return

        tenant_id = normalize_tenant_id(expected_tenant_id)
        for state in states:
            require_same_tenant(tenant_id, state.tenant_id)
        if gol_target and (
            business_values is None or len(business_values) != len(states)
        ):
            raise GraphOperationError(
                "graph_contract", "GOL state provenance unavailable"
            )
        effects = [
            self.state_write_effect(state, gol_target)
            if gol_target
            else make_gol_state_effect(
                operation="write",
                tenant_id=tenant_id,
                destination="eskg",
                purpose="persistence",
                derived=True,
                instance_id=f"state:{state.entity_id}:{state.event_id}:{state.state_type}",
                proposal=state.state_value,
            )
            for state in states
        ]
        async with protected_gol_effects(
            effects, tenant_id=tenant_id
        ) as receipts:
            params: list[
                tuple[str, str, str, str, str | None, datetime, str]
            ] = []
            for index, (state, effect, receipt) in enumerate(
                zip(states, effects, receipts, strict=True)
            ):
                require_same_tenant(tenant_id, state.tenant_id)
                if not receipt:
                    raise GraphOperationError(
                        "graph_contract", "GOL state receipt unavailable"
                    )
                if gol_target and business_values is not None:
                    business_value, business_receipt = business_values[index]
                    value = {
                        **state.state_value,
                        "gol_value": business_value,
                        "gol_receipt": business_receipt,
                        "gol_state_symbol_key": gol_target,
                        "gol_state_id": effect.instance_id,
                        "gol_state_value": effect.proposal,
                        "gol_state_receipt": receipt,
                    }
                else:
                    proposal = effect.proposal
                    if proposal is None:
                        raise GraphOperationError(
                            "graph_contract", "GOL state proposal unavailable"
                        )
                    value = _derived_state_payload(proposal, receipt)
                state_json = orjson.dumps(value).decode()
                geom_wkt = None
                if "lat" in value and "lon" in value:
                    geom_wkt = f"SRID=4326;POINT({value['lon']} {value['lat']})"

                params.append(
                    (
                        state.entity_id,
                        state.event_id,
                        state.state_type,
                        state_json,
                        geom_wkt,
                        state.event_time,
                        tenant_id,
                    )
                )

            query: sql.Composable = sql.SQL("""
                INSERT INTO entity_states (
                    entity_id, event_id, state_type, state_value, geom, event_time,
                    tenant_id
                )
                VALUES (%s, %s, %s, %s::jsonb, ST_GeomFromEWKT(%s), %s, %s)
            """)
            if preserve_observation:
                # The state is unique per observation, while the vectors are
                # unique per space. Preserve the first state and both receipts.
                query += sql.SQL("""
                    ON CONFLICT (tenant_id, entity_id, event_id, event_time)
                    DO UPDATE SET state_value = entity_states.state_value
                    WHERE entity_states.state_type = EXCLUDED.state_type
                      AND entity_states.state_value->>'gol_state_id' =
                          EXCLUDED.state_value->>'gol_state_id'
                      AND entity_states.state_value->>'gol_state_symbol_key' =
                          EXCLUDED.state_value->>'gol_state_symbol_key'
                      AND entity_states.state_value->'gol_value' =
                          EXCLUDED.state_value->'gol_value'
                      AND (entity_states.state_value->'gol_state_value') -
                          ARRAY['model_name','model_version','modality','raw_modality'] =
                          (EXCLUDED.state_value->'gol_state_value') -
                          ARRAY['model_name','model_version','modality','raw_modality']
                """)
            async with conn.cursor() as cur:
                await cur.executemany(query, params)
                if preserve_observation and cur.rowcount != len(params):
                    raise GraphOperationError(
                        "graph_contract", "Entity observation conflict"
                    )

    async def insert_entity_states_batch(
        self, states: list[EntityStateRecord]
    ) -> None:
        """Appends one tenant's states in an authorized transaction."""
        if not states:
            return

        tenant_id = normalize_tenant_id(states[0].tenant_id)
        for state in states:
            require_same_tenant(tenant_id, state.tenant_id)
        effects = [
            make_gol_state_effect(
                operation="write",
                tenant_id=tenant_id,
                destination="eskg",
                purpose="persistence",
                derived=True,
                instance_id=f"state:{state.entity_id}:{state.event_id}:{state.state_type}",
                proposal=state.state_value,
            )
            for state in states
        ]
        async with protected_gol_effects(effects, tenant_id=tenant_id):
            async with self._client.tenant_connection(tenant_id) as conn:
                async with conn.transaction():
                    await self.insert_entity_states_batch_on_connection(
                        conn, states, expected_tenant_id=tenant_id
                    )

            logger.debug(
                "entity_states_batch_inserted",
                tenant_id=tenant_id,
                count=len(states),
            )
