//! Apache AGE adapter for entity relations.

use std::collections::HashSet;
use std::sync::OnceLock;

use anyhow::{Context, Result, bail};
use serde_json::Value;
use sqlx::encode::IsNull;
use sqlx::error::BoxDynError;
use sqlx::postgres::{PgArgumentBuffer, PgTypeInfo};
use sqlx::{AssertSqlSafe, Encode, Postgres, Row, Type};

use crate::adapters::outbound::database::connection::{
    Database, tenant_schema_name,
};
use crate::application::ports::relations_store::{
    GolReference, GraphEdge, GraphNode, GraphNodeKind, GraphSubgraph,
    RELATION_ENDPOINTS, RelationsStore, validate_relation,
};

const HARD_LIMIT: i64 = 50;
const RELATION_ENDPOINT_QUERY: &str = r#"
    MATCH (source)-[relation]->(target)
    WHERE relation.id = $id AND relation.tenant_id = $tenant_id
      AND source.tenant_id = $tenant_id AND target.tenant_id = $tenant_id
    RETURN [source, target] AS path_nodes, [relation] AS path_edges,
           [id(source), id(relation), id(target)] AS path_key
"#;
const HARD_K_MAX: u8 = 3;

/// Encodes a raw AGE parameter with its extension-owned PostgreSQL type.
pub(crate) struct AgeParameter(String);

impl AgeParameter {
    /// Serializes a JSON map without assigning PostgreSQL's text or jsonb OID.
    pub(crate) fn from_json(value: &Value) -> Self {
        Self(value.to_string())
    }
}

impl Type<Postgres> for AgeParameter {
    fn type_info() -> PgTypeInfo {
        PgTypeInfo::with_name("agtype")
    }

    fn compatible(ty: &PgTypeInfo) -> bool {
        *ty == PgTypeInfo::with_name("agtype")
    }
}

impl Encode<'_, Postgres> for AgeParameter {
    fn encode_by_ref(
        &self,
        buffer: &mut PgArgumentBuffer,
    ) -> Result<IsNull, BoxDynError> {
        // AGE's binary receive function reserves the first byte for the
        // protocol version and parses the remaining bytes as textual agtype.
        buffer.push(1);
        buffer.extend(self.0.as_bytes());
        Ok(IsNull::No)
    }

    fn size_hint(&self) -> usize {
        self.0.len().saturating_add(1)
    }
}

/// Validates an AGE graph identifier before interpolating it into SQL.
pub(crate) fn validate_graph_name(graph_name: &str) -> Result<&str> {
    let g = graph_name.trim();
    if g.is_empty() {
        bail!("graph_name is empty");
    }
    if !g.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_') {
        bail!("graph_name contains invalid characters");
    }
    Ok(g)
}

/// Orders two identifiers for deterministic synthetic edge identity.
fn canonical_pair<'a>(a: &'a str, b: &'a str) -> (&'a str, &'a str) {
    if a <= b { (a, b) } else { (b, a) }
}

pub struct PgAgeRelationsStore {
    database: Database,
}

impl PgAgeRelationsStore {
    /// Creates an AGE relations adapter over tenant-scoped transactions.
    pub fn new(database: Database) -> Self {
        Self { database }
    }

    /// Bounds relation result counts to the public traversal contract.
    fn clamp_limit(limit: usize) -> i64 {
        i64::try_from(limit)
            .unwrap_or(i64::MAX)
            .clamp(1, HARD_LIMIT)
    }

    /// Bounds traversal depth before generating the static Cypher fragment.
    fn clamp_k(k: u8) -> u8 {
        k.clamp(1, HARD_K_MAX)
    }

    /// Enables AGE operators for the current tenant transaction only.
    async fn set_age_search_path(
        tx: &mut sqlx::Transaction<'static, sqlx::Postgres>,
        tenant_id: &str,
    ) -> Result<()> {
        let schema = tenant_schema_name(tenant_id)?;
        sqlx::query("SELECT set_config('search_path', $1, true)")
            .bind(format!("ag_catalog, {schema}, public"))
            .execute(&mut **tx)
            .await
            .context("Failed to set search_path for AGE")?;
        Ok(())
    }

    /// Builds the bounded Cypher traversal query for a validated depth.
    fn cypher_query(k: u8) -> &'static str {
        static ONE_HOP: OnceLock<String> = OnceLock::new();
        static TWO_HOPS: OnceLock<String> = OnceLock::new();
        static THREE_HOPS: OnceLock<String> = OnceLock::new();
        let (query, depth) = match Self::clamp_k(k) {
            1 => (&ONE_HOP, 1),
            2 => (&TWO_HOPS, 2),
            _ => (&THREE_HOPS, 3),
        };
        query.get_or_init(|| Self::build_cypher_query(depth))
    }

    fn build_cypher_query(k: u8) -> String {
        let mut alternatives = Vec::with_capacity(usize::from(k));
        for depth in 1..=k {
            let mut pattern =
                String::from("(n0 {id: $id, tenant_id: $tenant_id})");
            let mut predicates = Vec::with_capacity(usize::from(depth) * 2);
            let mut nodes = Vec::with_capacity(usize::from(depth) + 1);
            let mut edges = Vec::with_capacity(usize::from(depth));
            nodes.push(String::from("n0"));

            // Native vertex and edge IDs distinguish direction and parallel
            // edges without comparing whole property payloads at
            // the path cutoff.
            let mut path_ids = Vec::with_capacity(2 * usize::from(depth) + 1);
            path_ids.push(String::from("id(n0)"));

            for index in 0..depth {
                let next = index + 1;
                pattern.push_str(&format!("-[r{index}]-(n{next})"));
                predicates.push(format!("n{next}.tenant_id = $tenant_id"));
                predicates.push(format!("r{index}.tenant_id = $tenant_id"));
                let signatures = RELATION_ENDPOINTS.iter().map(|(relation, source, target)| {
                    format!("(label(r{index}) = '{relation}' AND ((label(n{index}) = '{}' AND label(n{next}) = '{}') OR (label(n{index}) = '{}' AND label(n{next}) = '{}')))", source.as_str(), target.as_str(), target.as_str(), source.as_str())
                }).collect::<Vec<_>>().join(" OR ");
                predicates.push(format!("({signatures})"));
                nodes.push(format!("n{next}"));
                edges.push(format!("r{index}"));
                path_ids.push(format!("id(r{index})"));
                path_ids.push(format!("id(n{next})"));
            }

            alternatives.push(format!(
                "MATCH {pattern}\nWHERE {}\nRETURN [{}] AS path_nodes, [{}] AS path_edges, [{}] AS path_key",
                predicates.join(" AND "),
                nodes.join(", "),
                edges.join(", "),
                path_ids.join(", "),
            ));
        }
        alternatives.join("\nUNION\n")
    }

    /// Builds SQL that preserves AGE's required parameter type.
    fn traversal_sql(graph_name: &str, cypher: &str) -> String {
        format!(
            r#"
            SELECT
              agtype_to_jsonb(path_nodes) AS path_nodes,
              agtype_to_jsonb(path_edges) AS path_edges
            FROM cypher('{graph_name}', $$
              {cypher}
            $$, $1) AS (path_nodes agtype, path_edges agtype, path_key agtype)
            ORDER BY agtype_to_jsonb(path_key)
            LIMIT $2
            "#
        )
    }

    /// Rejects ontology labels and malformed provenance before authorization.
    fn extract_vertex(value: &Value, side: &'static str) -> Result<GraphNode> {
        let mut props = value
            .get("properties")
            .cloned()
            .ok_or_else(|| anyhow::anyhow!("Missing {side}.properties"))?;

        let id = props
            .get("id")
            .and_then(|v| v.as_str())
            .filter(|id| !id.is_empty())
            .ok_or_else(|| anyhow::anyhow!("Missing {side}.properties.id"))?
            .to_string();

        let kind = GraphNodeKind::from_label(
            value
                .get("label")
                .and_then(|v| v.as_str())
                .ok_or_else(|| anyhow::anyhow!("Missing {side}.label"))?,
        )?;
        let ontology_ref: Option<GolReference> = match props
            .as_object_mut()
            .and_then(|props| props.remove("ontology_ref"))
        {
            None => None,
            Some(reference) => Some(
                serde_json::from_value(reference)
                    .context("Malformed ontology reference")?,
            ),
        };
        if let Some(reference) = &ontology_ref {
            let tenant_id = props
                .get("tenant_id")
                .and_then(Value::as_str)
                .context("Missing graph vertex tenant")?;
            reference.validate(tenant_id, kind)?;
        }

        Ok(GraphNode {
            id,
            kind,
            ontology_ref,
            properties: props,
        })
    }

    /// Restores the stored edge direction from AGE graph identifiers.
    fn edge_endpoints<'a>(
        edge: &Value,
        left: &'a Value,
        right: &'a Value,
    ) -> Result<(&'a Value, &'a Value)> {
        let start_id = edge
            .get("start_id")
            .ok_or_else(|| anyhow::anyhow!("Missing edge.start_id"))?;
        let left_id = left
            .get("id")
            .ok_or_else(|| anyhow::anyhow!("Missing path node id"))?;
        let right_id = right
            .get("id")
            .ok_or_else(|| anyhow::anyhow!("Missing path node id"))?;

        if start_id == left_id {
            Ok((left, right))
        } else if start_id == right_id {
            Ok((right, left))
        } else {
            bail!("AGE edge start_id does not match its path endpoints")
        }
    }

    /// Uses a stored edge identity or derives one deterministically.
    fn extract_edge_id(value: &Value, from_id: &str, to_id: &str) -> String {
        // Prefer AGE edge id if present. If not, build a DIRECTIONLESS id to
        // avoid accidentally encoding direction that may not be
        // meaningful to callers.
        value
            .get("id")
            .and_then(|v| v.as_str())
            .map(str::to_owned)
            .or_else(|| {
                value
                    .get("id")
                    .and_then(|v| v.as_i64())
                    .map(|i| i.to_string())
            })
            .unwrap_or_else(|| {
                let (a, b) = canonical_pair(from_id, to_id);
                let mut s = String::with_capacity(a.len() + 1 + b.len());
                s.push_str(a);
                s.push('-');
                s.push_str(b);
                s
            })
    }

    /// Separates an AGE edge label from its remaining properties.
    fn extract_edge_label_props(value: Value) -> Result<(String, Value)> {
        let Value::Object(mut fields) = value else {
            bail!("Missing AGE edge structural relation");
        };
        let Some(Value::String(label)) = fields.remove("label") else {
            bail!("Missing AGE edge structural relation");
        };

        let props = fields
            .remove("properties")
            .unwrap_or_else(|| Value::Object(Default::default()));

        Ok((label, props))
    }
}

#[async_trait::async_trait]
impl RelationsStore for PgAgeRelationsStore {
    async fn relation_endpoints(
        &self,
        tenant_id: &str,
        graph_name: &str,
        relation_id: &str,
    ) -> Result<(GraphNode, GraphNode)> {
        let graph_name = validate_graph_name(graph_name)?;
        let mut tx = self.database.tenant(tenant_id).await?;
        Self::set_age_search_path(&mut tx, tenant_id).await?;
        let query = Self::traversal_sql(graph_name, RELATION_ENDPOINT_QUERY);
        let params =
            serde_json::json!({"id":relation_id,"tenant_id":tenant_id});
        let row = sqlx::query(AssertSqlSafe(query))
            .bind(AgeParameter::from_json(&params))
            .bind(1_i64)
            .fetch_optional(&mut *tx)
            .await?
            .context("Relation unavailable")?;
        let nodes: Value = row.try_get("path_nodes")?;
        let edges: Value = row.try_get("path_edges")?;
        let from = Self::extract_vertex(
            nodes.get(0).context("Missing relation endpoint")?,
            "from",
        )?;
        let to = Self::extract_vertex(
            nodes.get(1).context("Missing relation endpoint")?,
            "to",
        )?;
        let label = edges
            .get(0)
            .and_then(|edge| edge.get("label"))
            .and_then(Value::as_str)
            .context("Missing relation kind")?;
        crate::application::ports::relations_store::validate_relation(
            label, from.kind, to.kind,
        )?;
        tx.commit().await?;
        Ok((from, to))
    }

    /// Traverses a bounded tenant AGE neighborhood through RLS.
    async fn k_hop_neighbors(
        &self,
        tenant_id: &str,
        graph_name: &str,
        entity_id: &str,
        k: u8,
        limit: usize,
    ) -> Result<GraphSubgraph> {
        let graph_name = validate_graph_name(graph_name)?;
        let lim = Self::clamp_limit(limit);
        let edge_limit = usize::try_from(lim)?;
        let k = Self::clamp_k(k);

        let mut tx = self.database.tenant(tenant_id).await?;
        Self::set_age_search_path(&mut tx, tenant_id).await?;

        let cypher = Self::cypher_query(k);

        // NOTE: graph name cannot be bound in AGE.
        let query = Self::traversal_sql(graph_name, cypher);

        let params = serde_json::json!({
            "id": entity_id,
            "tenant_id": tenant_id,
        });

        let rows = sqlx::query(AssertSqlSafe(query))
            // AGE requires a syntactically raw parameter and rejects casts.
            // The wrapper supplies agtype through PostgreSQL's bind protocol.
            .bind(AgeParameter::from_json(&params))
            .bind(lim)
            .fetch_all(&mut *tx)
            .await
            .context("Failed to query AGE neighbors")?;

        tx.commit()
            .await
            .context("Failed to commit AGE neighbors tx")?;

        let mut nodes = Vec::with_capacity(rows.len().saturating_mul(2));
        let mut edges = Vec::with_capacity(rows.len());

        let mut seen_nodes: HashSet<String> =
            HashSet::with_capacity(rows.len().saturating_mul(2));
        let mut seen_edges: HashSet<String> =
            HashSet::with_capacity(rows.len());

        'paths: for row in rows {
            let path_nodes: Value =
                row.try_get("path_nodes").context("Missing path_nodes")?;
            let path_edges: Value =
                row.try_get("path_edges").context("Missing path_edges")?;
            let path_nodes = path_nodes.as_array().ok_or_else(|| {
                anyhow::anyhow!("path_nodes is not an array")
            })?;
            let Value::Array(path_edges) = path_edges else {
                bail!("path_edges is not an array");
            };

            for (node_pair, edge) in path_nodes.windows(2).zip(path_edges) {
                let Some(left) = node_pair.first() else {
                    continue;
                };
                let Some(right) = node_pair.get(1) else {
                    continue;
                };
                let (from_v, to_v) = Self::edge_endpoints(&edge, left, right)?;
                let from = Self::extract_vertex(from_v, "from_v")?;
                let to = Self::extract_vertex(to_v, "to_v")?;
                let edge_id = Self::extract_edge_id(&edge, &from.id, &to.id);
                let (label, props) = Self::extract_edge_label_props(edge)?;
                validate_relation(&label, from.kind, to.kind)?;
                if !seen_edges.insert(edge_id) {
                    continue;
                }

                let from_id = from.id.clone();
                let to_id = to.id.clone();
                if seen_nodes.insert(from_id.clone()) {
                    nodes.push(from);
                }
                if seen_nodes.insert(to_id.clone()) {
                    nodes.push(to);
                }

                edges.push(GraphEdge {
                    from_id,
                    to_id,
                    label,
                    properties: props,
                });
                if edges.len() >= edge_limit {
                    break 'paths;
                }
            }
        }

        Ok(GraphSubgraph { nodes, edges })
    }
}

#[cfg(test)]
mod tests {
    use anyhow::{Context, Result};
    use sqlx::postgres::PgPoolOptions;
    use testcontainers_modules::testcontainers::core::{
        IntoContainerPort, WaitFor,
    };
    use testcontainers_modules::testcontainers::runners::AsyncRunner;
    use testcontainers_modules::testcontainers::{GenericImage, ImageExt};

    use super::*;

    #[test]
    fn validate_graph_name_is_strict() -> anyhow::Result<()> {
        assert_eq!(validate_graph_name("galadril_graph")?, "galadril_graph");
        assert!(validate_graph_name("").is_err());
        assert!(validate_graph_name(" ").is_err());
        assert!(validate_graph_name("a-b").is_err());
        assert!(validate_graph_name("a;drop").is_err());
        assert!(validate_graph_name("a/b").is_err());
        Ok(())
    }

    #[test]
    fn canonical_pair_is_stable() {
        assert_eq!(canonical_pair("b", "a"), ("a", "b"));
        assert_eq!(canonical_pair("a", "b"), ("a", "b"));
    }

    #[test]
    fn clamp_limit_and_k_are_bounded() {
        assert_eq!(PgAgeRelationsStore::clamp_limit(0), 1);
        assert_eq!(PgAgeRelationsStore::clamp_limit(999), 50);
        assert_eq!(PgAgeRelationsStore::clamp_k(0), 1);
        assert_eq!(PgAgeRelationsStore::clamp_k(9), 3);
    }

    #[test]
    fn traversal_uses_bounded_explicit_relationships() {
        let query = PgAgeRelationsStore::cypher_query(3);

        assert_eq!(query.matches("MATCH ").count(), 3);
        assert!(query.contains("-[r2]-(n3)"));
        assert!(!query.contains("[*"));
        assert!(!query.contains("relationships("));
        assert!(query.contains("label(r0)"));
        assert!(query.contains("label(n0)"));
    }

    #[test]
    fn vertex_parser_rejects_business_labels() {
        let vertex = serde_json::json!({
            "label": "Person",
            "properties": {"id": "entity-1", "tenant_id": "tenant-a"}
        });
        assert!(PgAgeRelationsStore::extract_vertex(&vertex, "node").is_err());
    }

    #[test]
    fn vertex_parser_separates_versioned_classification() -> Result<()> {
        let mut vertex = serde_json::json!({
            "label": "Entity",
            "properties": {
                "id": "evt_entity", "tenant_id": "tenant-a",
                "ontology_ref": {
                    "tenant_id": "tenant-a", "ontology_id": "operations.people",
                    "ontology_version":"1.2.3",
                    "source_revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "generation_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    "symbol_key":"operations.people::Person", "symbol_kind":"entity"
                }
            }
        });
        let node = PgAgeRelationsStore::extract_vertex(&vertex, "node")?;
        assert_eq!(node.kind, GraphNodeKind::Entity);
        assert_eq!(
            node.ontology_ref
                .as_ref()
                .map(|reference| reference.symbol_key.as_str()),
            Some("operations.people::Person")
        );
        assert!(node.properties.get("ontology_ref").is_none());
        let reference = vertex
            .get_mut("properties")
            .and_then(|properties| properties.get_mut("ontology_ref"))
            .context("Missing test reference")?;
        reference
            .as_object_mut()
            .context("Test reference is not an object")?
            .insert("tenant_id".into(), Value::String("tenant-b".into()));
        assert!(PgAgeRelationsStore::extract_vertex(&vertex, "node").is_err());
        Ok(())
    }

    #[test]
    fn relation_contract_rejects_wrong_direction_and_business_names()
    -> Result<()> {
        for &(label, source, target) in RELATION_ENDPOINTS {
            validate_relation(label, source, target)?;
        }
        assert!(
            validate_relation(
                "TRIGGERS",
                GraphNodeKind::Entity,
                GraphNodeKind::Event
            )
            .is_err()
        );
        assert!(
            validate_relation(
                "DERIVED_FROM",
                GraphNodeKind::Event,
                GraphNodeKind::Entity
            )
            .is_err()
        );
        assert!(
            validate_relation(
                "PERSON_EMPLOYER",
                GraphNodeKind::Entity,
                GraphNodeKind::Entity
            )
            .is_err()
        );
        Ok(())
    }

    #[test]
    fn vertex_parser_rejects_removed_ontology_provenance() {
        let vertex = serde_json::json!({
            "label":"Entity",
            "properties":{"id":"person","tenant_id":"tenant-a",
                "ontology_ref":{"tenant_id":"tenant-a","ontology_id":"operations",
                    "revision_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "resource_id":"object.person","resource_kind":"object_type"}
            }
        });
        assert!(PgAgeRelationsStore::extract_vertex(&vertex, "node").is_err());
    }

    #[test]
    fn traversal_sql_keeps_age_parameter_unmodified() {
        let query =
            PgAgeRelationsStore::traversal_sql("galadril_dev", "RETURN $id");

        assert!(query.contains("$$, $1)"));
        assert!(!query.contains("$1::"));
    }

    #[test]
    fn age_parameter_declares_the_extension_type() {
        assert_eq!(
            <AgeParameter as Type<Postgres>>::type_info(),
            PgTypeInfo::with_name("agtype")
        );
    }

    #[tokio::test]
    async fn age_parameter_uses_the_postgres_bind_protocol() -> Result<()> {
        let container = GenericImage::new(
            "ghcr.io/aeluin-technologies/galadril-database",
            "latest",
        )
        .with_exposed_port(5432.tcp())
        .with_wait_for(WaitFor::message_on_stderr(
            "database system is ready to accept connections",
        ))
        .with_wait_for(WaitFor::message_on_stderr(
            "database system is ready to accept connections",
        ))
        .with_cmd([
            "postgres",
            "-c",
            "listen_addresses=*",
            "-c",
            "shared_preload_libraries=timescaledb,age,pg_cron,pg_stat_statements,pg_wait_sampling,pg_textsearch",
        ])
        .with_env_var("POSTGRES_PASSWORD", "postgres")
        .start()
        .await
        .context("AGE test container failed")?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let pool = PgPoolOptions::new()
            .max_connections(1)
            .connect(&format!(
                "postgres://postgres:postgres@{host}:{port}/postgres"
            ))
            .await?;
        let mut connection = pool.acquire().await?;
        sqlx::query("SET search_path = ag_catalog, public")
            .execute(&mut *connection)
            .await?;
        sqlx::query("SELECT create_graph('age_parameter_test')")
            .execute(&mut *connection)
            .await?;

        let value: Value = sqlx::query_scalar(
            r#"
            SELECT agtype_to_jsonb(value)
            FROM cypher('age_parameter_test', $$
              RETURN $value
            $$, $1) AS (value agtype)
            "#,
        )
        .bind(AgeParameter::from_json(
            &serde_json::json!({"value": "bound"}),
        ))
        .fetch_one(&mut *connection)
        .await?;

        assert_eq!(value, serde_json::json!("bound"));

        sqlx::query(
            r#"
            SELECT * FROM cypher('age_parameter_test', $$
              CREATE
                (source:Entity {tenant_id: 'tenant-a', id: 'source'}),
                (target:Event {tenant_id: 'tenant-a', id: 'target'}),
                (other:Event {tenant_id: 'tenant-a', id: 'other'}),
                (source)-[:DERIVED_FROM {tenant_id: 'tenant-a', id: 'target-relation'}]->(target),
                (source)-[:DERIVED_FROM {tenant_id: 'tenant-a'}]->(other)
              RETURN source
            $$) AS (source agtype)
            "#,
        )
        .execute(&mut *connection)
        .await
        .context("AGE graph fixture creation failed")?;
        let rows =
            sqlx::query(AssertSqlSafe(PgAgeRelationsStore::traversal_sql(
                "age_parameter_test",
                PgAgeRelationsStore::cypher_query(2),
            )))
            .bind(AgeParameter::from_json(
                &serde_json::json!({"tenant_id": "tenant-a", "id": "source"}),
            ))
            .bind(10_i64)
            .fetch_all(&mut *connection)
            .await
            .context("AGE graph traversal failed")?;

        assert_eq!(rows.len(), 2);

        let endpoints = sqlx::query(AssertSqlSafe(PgAgeRelationsStore::traversal_sql(
            "age_parameter_test",
            RELATION_ENDPOINT_QUERY,
        )))
        .bind(AgeParameter::from_json(
            &serde_json::json!({"tenant_id": "tenant-a", "id": "target-relation"}),
        ))
        .bind(1_i64)
        .fetch_one(&mut *connection)
        .await
        .context("AGE relation endpoint lookup failed")?;
        let endpoints: Value = endpoints.try_get("path_nodes")?;
        assert_eq!(
            endpoints
                .pointer("/1/properties/id")
                .and_then(Value::as_str),
            Some("target")
        );

        let query = PgAgeRelationsStore::traversal_sql(
            "age_parameter_test",
            PgAgeRelationsStore::cypher_query(2),
        );
        let parameters =
            serde_json::json!({"tenant_id": "tenant-a", "id": "source"});
        let first_path: Value = sqlx::query(AssertSqlSafe(query.clone()))
            .bind(AgeParameter::from_json(&parameters))
            .bind(1_i64)
            .fetch_one(&mut *connection)
            .await?
            .try_get("path_nodes")?;
        assert_eq!(
            first_path
                .pointer("/1/properties/id")
                .and_then(Value::as_str),
            Some("target")
        );

        let unordered =
            query.replace("ORDER BY agtype_to_jsonb(path_key)", "");
        for (name, statement) in [("unordered", unordered), ("ordered", query)]
        {
            let explain =
                format!("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}");
            let plan: Value = sqlx::query_scalar(AssertSqlSafe(explain))
                .bind(AgeParameter::from_json(&parameters))
                .bind(1_i64)
                .fetch_one(&mut *connection)
                .await?;
            println!("AGE {name} plan: {plan}");
        }
        Ok(())
    }
}
#[test]
fn edge_projection_reuses_the_owned_property_buffer() -> Result<()> {
    let edge = serde_json::json!({
        "id": 42,
        "label": "DERIVED_FROM",
        "properties": {"description": "projection payload"},
    });
    let original = edge
        .pointer("/properties/description")
        .and_then(Value::as_str)
        .context("Missing fixture property")?
        .as_ptr();

    let (label, properties) =
        PgAgeRelationsStore::extract_edge_label_props(edge)?;
    let description = properties
        .get("description")
        .and_then(Value::as_str)
        .context("Missing edge property")?;
    assert_eq!(label, "DERIVED_FROM");
    assert_eq!(description, "projection payload");
    assert_eq!(description.as_ptr(), original);
    Ok(())
}
