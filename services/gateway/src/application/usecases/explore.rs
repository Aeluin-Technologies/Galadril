//! Entity exploration use cases (search + relations) with permission filtering
//! via Loth.

use std::collections::HashSet;
use std::sync::Arc;

use anyhow::{Context, Result};
use serde_json::Value;

use super::gol::redact_worker_provenance;
use crate::application::ports::entity_state_store::EntityStateStore;
use crate::application::ports::relations_store::{
    GraphEdge, GraphNode, GraphNodeKind, GraphSubgraph, RelationsStore,
};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};

const HARD_LIMIT: usize = 50;

#[derive(Debug, Clone)]
pub struct SearchHit {
    pub entity_id: String,
    pub metadata: Value,
}

pub struct ExploreService {
    states: Arc<dyn EntityStateStore>,
    relations: Arc<dyn RelationsStore>,
    auth: Arc<dyn Authorization>,
    /// AGE graph name within each tenant schema.
    graph_name: String,
}

impl ExploreService {
    pub async fn relation_context_root(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        id: &str,
    ) -> Result<String> {
        let (from, to) = self
            .relations
            .relation_endpoints(tenant, &self.graph_name, id)
            .await?;
        for node in [&from, &to] {
            let (resource_type, resource_id) =
                map_graph_node_to_resource(node)
                    .context("Relation endpoint unavailable")?;
            anyhow::ensure!(
                self.auth
                    .is_authorized(
                        user,
                        tenant,
                        Permission::View,
                        resource_type,
                        resource_id,
                        Some(context)
                    )
                    .await?,
                "Relation endpoint unavailable"
            );
        }
        Ok(from.id)
    }

    /// Creates the exploration service over search, graph, and authorization.
    pub fn new(
        states: Arc<dyn EntityStateStore>,
        relations: Arc<dyn RelationsStore>,
        auth: Arc<dyn Authorization>,
        graph_name: impl Into<String>,
    ) -> Self {
        Self {
            states,
            relations,
            auth,
            graph_name: graph_name.into(),
        }
    }

    /// Searches entity states and returns only individually visible results.
    pub async fn search_entities_by_name(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        query: &str,
        limit: usize,
    ) -> Result<Vec<SearchHit>> {
        let lim = limit.clamp(1, HARD_LIMIT);
        let candidates = self
            .states
            .search_by_name(tenant_id, query, lim)
            .await
            .context("Failed to search candidates")?;

        let mut out = Vec::with_capacity(candidates.len());
        for row in candidates {
            let ctx = QueryContext {
                entity_id: Some(row.entity_id.clone()),
                modality: None,
                state_type: row.state_type.clone(),
                gis_zone: None,
                ..policy_context.clone()
            };

            let ok = self
                .auth
                .is_authorized(
                    user_id,
                    tenant_id,
                    Permission::View,
                    "entity_state",
                    &row.entity_id,
                    Some(&ctx),
                )
                .await
                .context("Failed to authorize search hit")?;

            let source_visible = if let Some(event_id) = row
                .metadata
                .get("event_id")
                .and_then(Value::as_str)
                .filter(|event_id| !event_id.is_empty())
            {
                self.auth
                    .is_authorized(
                        user_id,
                        tenant_id,
                        Permission::View,
                        "event",
                        event_id,
                        Some(&ctx),
                    )
                    .await
                    .context("Failed to authorize search evidence")?
            } else {
                false
            };
            if ok && source_visible {
                out.push(SearchHit {
                    entity_id: row.entity_id,
                    metadata: redact_worker_provenance(row.metadata),
                });
            }
        }

        Ok(out)
    }

    /// Hydrates a graph neighborhood and filters every node and edge by view.
    pub async fn entity_relations_filtered(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        entity_id: &str,
        depth: u8,
        limit: usize,
    ) -> Result<GraphSubgraph> {
        let lim = limit.clamp(1, HARD_LIMIT);

        let administrator = self
            .auth
            .is_authorized(
                user_id,
                tenant_id,
                Permission::Manage,
                "tenant",
                tenant_id,
                Some(policy_context),
            )
            .await
            .context("Failed to authorize graph property access")?;
        let raw = self
            .relations
            .k_hop_neighbors(
                tenant_id,
                &self.graph_name,
                entity_id,
                depth,
                lim,
            )
            .await
            .context("Failed to fetch relations from AGE")?;

        let mut filtered_nodes: Vec<GraphNode> =
            Vec::with_capacity(raw.nodes.len());

        for node in raw.nodes {
            let Some((resource_type, resource_id)) =
                map_graph_node_to_resource(&node)
            else {
                continue;
            };

            let ctx = QueryContext {
                entity_id: Some(resource_id.to_owned()),
                modality: None,
                state_type: None,
                gis_zone: None,
                ..policy_context.clone()
            };

            let ok = self
                .auth
                .is_authorized(
                    user_id,
                    tenant_id,
                    Permission::View,
                    resource_type,
                    resource_id,
                    Some(&ctx),
                )
                .await
                .context("Failed to authorize relation node")?;

            let source_visible = if node.kind == GraphNodeKind::State {
                if let Some(event_id) = node
                    .properties
                    .get("event_id")
                    .and_then(Value::as_str)
                    .filter(|id| !id.is_empty())
                {
                    self.auth
                        .is_authorized(
                            user_id,
                            tenant_id,
                            Permission::View,
                            "event",
                            event_id,
                            Some(&ctx),
                        )
                        .await
                        .context("Failed to authorize graph state evidence")?
                } else {
                    false
                }
            } else {
                true
            };

            if ok && source_visible {
                filtered_nodes.push(GraphNode {
                    id: node.id,
                    kind: node.kind,
                    ontology_ref: if administrator {
                        node.ontology_ref
                    } else {
                        None
                    },
                    properties: if administrator {
                        redact_worker_provenance(node.properties)
                    } else {
                        serde_json::json!({})
                    },
                });
            }
        }

        // Index only visible nodes. Edges require both endpoints and an
        // authorized event to establish the provenance of the relationship.
        let mut allowed_nodes = HashSet::with_capacity(filtered_nodes.len());
        let mut allowed_events = HashSet::new();
        for node in &filtered_nodes {
            allowed_nodes.insert(node.id.as_str());
            if node.kind == GraphNodeKind::Event {
                allowed_events.insert(node.id.as_str());
            }
        }

        let mut filtered_edges: Vec<GraphEdge> =
            Vec::with_capacity(raw.edges.len());
        for edge in raw.edges {
            if allowed_nodes.contains(edge.from_id.as_str()) &&
                allowed_nodes.contains(edge.to_id.as_str()) &&
                (allowed_events.contains(edge.from_id.as_str()) ||
                    allowed_events.contains(edge.to_id.as_str()))
            {
                filtered_edges.push(GraphEdge {
                    from_id: edge.from_id,
                    to_id: edge.to_id,
                    label: edge.label,
                    properties: if administrator {
                        redact_worker_provenance(edge.properties)
                    } else {
                        serde_json::json!({})
                    },
                });
            }
        }

        // A visible vertex reached only through a denied bridge cannot
        // establish membership in the requested neighborhood.
        let reachable = reachable_from(entity_id, depth, &filtered_edges);
        filtered_nodes.retain(|node| reachable.contains(node.id.as_str()));
        filtered_edges.retain(|edge| {
            reachable.contains(edge.from_id.as_str()) &&
                reachable.contains(edge.to_id.as_str())
        });
        Ok(GraphSubgraph {
            nodes: filtered_nodes,
            edges: filtered_edges,
        })
    }
}

/// Traverse the approved undirected neighborhood only. Retain the stored
/// direction when delivering the original edges.
fn reachable_from(
    root: &str,
    depth: u8,
    edges: &[GraphEdge],
) -> HashSet<String> {
    let mut reached = HashSet::from([root.to_owned()]);
    for _ in 0..depth.clamp(1, 3) {
        let mut next = HashSet::new();
        for edge in edges {
            if reached.contains(&edge.from_id) {
                next.insert(edge.to_id.clone());
            }
            if reached.contains(&edge.to_id) {
                next.insert(edge.from_id.clone());
            }
        }
        reached.extend(next);
    }
    reached
}

/// Maps the current AGE node contract to its SpiceDB resource namespace.
fn map_graph_node_to_resource(n: &GraphNode) -> Option<(&'static str, &str)> {
    match n.kind {
        GraphNodeKind::Entity => Some(("entity_state", &n.id)),
        GraphNodeKind::Event => Some(("event", &n.id)),
        GraphNodeKind::State => n
            .properties
            .get("entity_id")
            .and_then(Value::as_str)
            .filter(|id| !id.is_empty())
            .map(|id| ("entity_state", id)),
        GraphNodeKind::LatentIdentity |
        GraphNodeKind::Inference |
        GraphNodeKind::Decision |
        GraphNodeKind::CausalVariable |
        GraphNodeKind::Metric => None,
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Result;

    use super::*;
    use crate::application::ports::relations_store::GolReference;

    struct MixedGraph;

    #[async_trait::async_trait]
    impl RelationsStore for MixedGraph {
        async fn k_hop_neighbors(
            &self,
            _tenant_id: &str,
            _graph_name: &str,
            _entity_id: &str,
            _k: u8,
            _limit: usize,
        ) -> Result<GraphSubgraph> {
            Ok(GraphSubgraph {
                nodes: vec![
                    GraphNode {
                        id: "evt_entity-1".into(),
                        kind: GraphNodeKind::Entity,
                        ontology_ref: Some(GolReference {
                            tenant_id: "tenant-a".into(),
                            ontology_id: "operations.people".into(),
                            ontology_version: "1.0.0".into(),
                            source_revision: "a".repeat(32),
                            generation_id: "b".repeat(32),
                            symbol_key: "operations.people::Person".into(),
                            symbol_kind: "entity".into(),
                        }),
                        properties: serde_json::json!({"label":"private", "gol_receipt":"private lineage"}),
                    },
                    GraphNode {
                        id: "visible-event".into(),
                        kind: GraphNodeKind::Event,
                        ontology_ref: None,
                        properties: serde_json::json!({"source":"visible"}),
                    },
                    GraphNode {
                        id: "hidden-event".into(),
                        kind: GraphNodeKind::Event,
                        ontology_ref: None,
                        properties: serde_json::json!({"source":"hidden"}),
                    },
                    GraphNode {
                        id: "behind-hidden-event".into(),
                        kind: GraphNodeKind::Entity,
                        ontology_ref: None,
                        properties: serde_json::json!({}),
                    },
                ],
                edges: vec![
                    GraphEdge {
                        from_id: "evt_entity-1".into(),
                        to_id: "visible-event".into(),
                        label: "OBSERVED".into(),
                        properties: serde_json::json!({"confidence":0.9, "gol_receipt":"private lineage"}),
                    },
                    GraphEdge {
                        from_id: "evt_entity-1".into(),
                        to_id: "hidden-event".into(),
                        label: "OBSERVED".into(),
                        properties: serde_json::json!({"confidence":0.8}),
                    },
                    GraphEdge {
                        from_id: "behind-hidden-event".into(),
                        to_id: "hidden-event".into(),
                        label: "OBSERVED".into(),
                        properties: serde_json::json!({}),
                    },
                ],
            })
        }
    }

    struct VisibleEventAuthorization;

    #[async_trait::async_trait]
    impl Authorization for VisibleEventAuthorization {
        async fn upsert_relationship(
            &self,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn delete_relationship(
            &self,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn is_authorized(
            &self,
            user_id: &str,
            _: &str,
            permission: Permission,
            resource_type: &str,
            resource_id: &str,
            _: Option<&QueryContext>,
        ) -> Result<bool> {
            if resource_type == "tenant" && permission == Permission::Manage {
                return Ok(user_id == "admin");
            }
            Ok(resource_type == "entity_state" ||
                (resource_type == "event" &&
                    resource_id == "visible-event"))
        }

        async fn invalidate_tenant_cache(&self, _: &str) {}
    }

    #[test]
    fn map_graph_node_uses_structural_kind_instead_of_identifier() -> Result<()>
    {
        let n = GraphNode {
            id: "opaque-event".to_string(),
            kind: GraphNodeKind::Event,
            ontology_ref: None,
            properties: serde_json::json!({}),
        };

        let (t, id) = map_graph_node_to_resource(&n)
            .context("Event has no authorization mapping")?;
        assert_eq!(t, "event");
        assert_eq!(id, "opaque-event");
        Ok(())
    }

    #[tokio::test]
    async fn graph_projection_excludes_hidden_event_and_unattributed_properties()
    -> Result<()> {
        struct EmptyStates;
        #[async_trait::async_trait]
        impl EntityStateStore for EmptyStates {
            async fn search_by_name(&self, _: &str, _: &str, _: usize) -> Result<Vec<crate::application::ports::entity_state_store::EntityStateRow>>{
                Ok(Vec::new())
            }

            async fn latest_states_for_entity(&self, _: &str, _: &str, _: usize) -> Result<Vec<crate::application::ports::entity_state_store::EntityStateRow>>{
                Ok(Vec::new())
            }
        }
        let service = ExploreService::new(
            Arc::new(EmptyStates),
            Arc::new(MixedGraph),
            Arc::new(VisibleEventAuthorization),
            "graph",
        );
        let graph = service
            .entity_relations_filtered(
                "tenant-a",
                "reader",
                &QueryContext::default(),
                "evt_entity-1",
                2,
                10,
            )
            .await?;
        assert_eq!(graph.nodes.len(), 2);
        assert!(graph.nodes.iter().all(|node| node.id != "hidden-event" &&
            node.properties == serde_json::json!({}) &&
            node.ontology_ref.is_none()));
        assert!(
            graph
                .nodes
                .iter()
                .any(|node| node.kind == GraphNodeKind::Entity)
        );
        assert!(
            graph
                .nodes
                .iter()
                .any(|node| node.kind == GraphNodeKind::Event)
        );
        assert_eq!(graph.edges.len(), 1);
        let visible_edge =
            graph.edges.first().context("Visible edge is missing")?;
        assert_eq!(visible_edge.to_id, "visible-event");
        assert_eq!(visible_edge.properties, serde_json::json!({}));
        let admin_graph = service
            .entity_relations_filtered(
                "tenant-a",
                "admin",
                &QueryContext::default(),
                "evt_entity-1",
                1,
                10,
            )
            .await?;
        assert_eq!(admin_graph.nodes.len(), 2);
        assert_eq!(admin_graph.edges.len(), 1);
        assert_eq!(
            admin_graph.edges.first().map(|edge| &edge.properties),
            Some(&serde_json::json!({"confidence": 0.9}))
        );
        assert!(
            admin_graph
                .nodes
                .iter()
                .all(|node| node.id != "hidden-event")
        );
        assert_eq!(
            admin_graph
                .nodes
                .iter()
                .find(|node| node.kind == GraphNodeKind::Entity)
                .map(|node| &node.properties),
            Some(&serde_json::json!({"label":"private"}))
        );
        assert_eq!(
            admin_graph
                .nodes
                .iter()
                .find(|node| node.kind == GraphNodeKind::Entity)
                .and_then(|node| node.ontology_ref.as_ref())
                .map(|reference| reference.symbol_key.as_str()),
            Some("operations.people::Person")
        );
        assert_eq!(
            admin_graph
                .edges
                .first()
                .context("Admin edge is missing")?
                .properties,
            serde_json::json!({"confidence":0.9})
        );
        Ok(())
    }
}
