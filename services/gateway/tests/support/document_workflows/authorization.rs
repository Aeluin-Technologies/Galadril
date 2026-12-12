use super::*;
#[derive(Default)]
struct RestrictedGraph {
    calls: std::sync::atomic::AtomicUsize,
}

#[async_trait::async_trait]
impl crate::application::usecases::authorization::Authorization
    for RestrictedGraph
{
    async fn upsert_relationship(
        &self,
        _: &str,
        _: &str,
        _: &str,
        _: &str,
        _: &str,
    ) -> anyhow::Result<()> {
        anyhow::bail!("Writes are not expected")
    }

    async fn delete_relationship(
        &self,
        _: &str,
        _: &str,
        _: &str,
        _: &str,
        _: &str,
    ) -> anyhow::Result<()> {
        anyhow::bail!("Writes are not expected")
    }

    async fn is_authorized(
        &self,
        _: &str,
        _: &str,
        _: crate::application::usecases::authorization::Permission,
        resource: &str,
        id: &str,
        context: Option<
            &crate::application::usecases::authorization::QueryContext,
        >,
    ) -> anyhow::Result<bool> {
        self.calls
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let context = context
            .ok_or_else(|| anyhow::anyhow!("Missing policy context"))?;
        Ok(context.state_type.as_deref() == Some("legal") &&
            (resource == "entity_state" && id == "visible" ||
                resource == "event" && id == "allowed"))
    }

    async fn invalidate_tenant_cache(&self, _: &str) {}
}

#[tokio::test]
async fn graph_links_require_independent_entity_and_event_authorization()
-> anyhow::Result<()> {
    use crate::application::ports::document_index::GraphLink;
    use crate::application::usecases::authorization::QueryContext;
    let links = vec![
        GraphLink {
            passage_id: "a".repeat(64),
            entity_id: "visible".into(),
            event_id: "allowed".into(),
            state_type: Some("legal".into()),
        },
        GraphLink {
            passage_id: "b".repeat(64),
            entity_id: "visible".into(),
            event_id: "forbidden".into(),
            state_type: Some("legal".into()),
        },
        GraphLink {
            passage_id: "c".repeat(64),
            entity_id: "hidden".into(),
            event_id: "allowed".into(),
            state_type: Some("legal".into()),
        },
    ];
    let selected = super::authorized_graph_links(
        &RestrictedGraph::default(),
        "tenant",
        "reader",
        &QueryContext::default(),
        links,
    )
    .await?;
    assert_eq!(selected.len(), 1);
    assert_eq!(
        selected.first().map(|link| link.passage_id.as_str()),
        Some("a".repeat(64).as_str())
    );
    Ok(())
}
#[tokio::test]
async fn graph_authorization_deduplicates_identical_policy_context_only()
-> anyhow::Result<()> {
    let auth = RestrictedGraph::default();
    let link = GraphLink {
        passage_id: "first".into(),
        entity_id: "visible".into(),
        event_id: "allowed".into(),
        state_type: Some("legal".into()),
    };
    let mut second = link.clone();
    second.passage_id = "second".into();
    let mut restricted = second.clone();
    restricted.state_type = Some("restricted".into());
    let selected = authorized_graph_links(
        &auth,
        "tenant",
        "reader",
        &QueryContext::default(),
        vec![link.clone(), second.clone(), restricted],
    )
    .await?;
    assert_eq!(selected.len(), 2);
    assert_eq!(auth.calls.load(std::sync::atomic::Ordering::Relaxed), 3);
    authorized_graph_links(
        &auth,
        "tenant",
        "reader",
        &QueryContext::default(),
        vec![link, second],
    )
    .await?;
    assert_eq!(auth.calls.load(std::sync::atomic::Ordering::Relaxed), 5);
    Ok(())
}
