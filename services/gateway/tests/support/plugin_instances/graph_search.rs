//! Search uses model admission, exact encoder receipts and ordinal fusion.

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};

use super::super::super::ranking::Ballot;
use super::super::Query;
use super::fixture::{Inventory, actor, install, item, service};
use crate::application::ports::conversation_agent::{
    AgentModelCatalog, AgentRequest, AgentStream, ConversationAgent,
    DocumentOperation,
};
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingProfiles,
};
use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::embedding::tests::fixture_profile;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Fault {
    None,
    WrongEncoder,
    PartialBatch,
    RevokeAfterLastBatch,
    RevokeRelease,
    RevokeSpace,
    DenyParticipant,
}

struct Runtime {
    profiles: Vec<EmbeddingProfile>,
    store: Arc<Inventory>,
    calls: AtomicUsize,
    fault: Fault,
}

#[async_trait::async_trait]
impl EmbeddingProfiles for Runtime {
    async fn profiles(
        &self,
        tenant: &str,
        role: crate::application::ports::embedding_profiles::EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>> {
        anyhow::ensure!(matches!(role,crate::application::ports::embedding_profiles::EmbeddingUse::Document));
        ensure!(tenant == "tenant");
        let calls = self.calls.load(Ordering::SeqCst);
        if (self.fault == Fault::RevokeSpace && calls >= 1) ||
            (self.fault == Fault::RevokeAfterLastBatch && calls >= 4)
        {
            return Ok(vec![]);
        }
        Ok(self.profiles.clone())
    }
}

#[async_trait::async_trait]
impl ConversationAgent for Runtime {
    async fn models(&self) -> Result<AgentModelCatalog> {
        bail!("No model catalog")
    }

    async fn start(&self, _: AgentRequest<'_>) -> Result<AgentStream> {
        bail!("No chat session")
    }

    async fn document_operation(
        &self,
        operation: DocumentOperation,
        request: Value,
    ) -> Result<Value> {
        self.calls.fetch_add(1, Ordering::SeqCst);
        ensure!(matches!(operation, DocumentOperation::Embed));
        let query = request
            .get("query")
            .and_then(Value::as_bool)
            .context("Missing direction")?;
        let texts = request
            .get("texts")
            .and_then(Value::as_array)
            .context("Missing texts")?;
        ensure!(if query {
            texts.len() == 1
        } else {
            (1..=32).contains(&texts.len())
        });
        let purpose = "document";
        let profile = self
            .profiles
            .iter()
            .find(|p| {
                let encoder = if query { p.query() } else { p.index() };
                request ==
                    json!({
                        "purpose":purpose, "texts":texts, "query":query,
                        "execution_id":encoder.execution_id()
                    })
            })
            .context("Unknown execution")?;
        let encoder = if query || self.fault == Fault::WrongEncoder {
            profile.query()
        } else {
            profile.index()
        };
        let mut vectors = Vec::new();
        for value in texts {
            let text = value.as_str().context("Expected text")?;
            let vector = match (query, text) {
                (true, "origin") | (false, "Item Link source") => [1., 0.],
                (false, "Link source Item target Item") => [0., 1.],
                (false, "Item Link target") => [-1., 0.],
                (false, label)
                    if (0..16).any(|n| {
                        label == format!("Item Link target{n}") ||
                            label ==
                                format!(
                                    "Link source Item target{n} Item"
                                )
                    }) =>
                {
                    [0., 1.]
                },
                _ => bail!("Unexpected or private text"),
            };
            vectors.push(
                vector
                    .into_iter()
                    .chain(std::iter::repeat_n(0., 1022))
                    .collect::<Vec<_>>(),
            );
        }
        if !query && self.fault == Fault::PartialBatch {
            ensure!(vectors.len() == 3);
            vectors.truncate(2);
        }
        if self.fault == Fault::RevokeRelease {
            self.store.revoked.store(true, Ordering::SeqCst);
        }
        Ok(json!({
            "profile_id":encoder.execution_id(), "encoder":encoder,
            "vectors":vectors
        }))
    }
}

#[tokio::test]
async fn thirty_three_distinct_labels_require_exactly_two_index_batches()
-> Result<()> {
    let installation = install();
    let root = item(&installation);
    let mut rows = vec![root.clone()];
    for n in 0..16 {
        let peer = item(&installation);
        let mut edge = item(&installation);
        edge.definition.kind = "relation".into();
        edge.definition.symbol = "Link".into();
        edge.body
            .roles
            .insert("source".into(), vec![root.instance_id.clone()]);
        edge.body
            .roles
            .insert(format!("target{n}"), vec![peer.instance_id.clone()]);
        rows.extend([peer, edge]);
    }
    let (api, store) = service(rows, 33, None);
    let profile = fixture_profile(1024, "v1")?;
    let query = serde_json::from_value(json!({
        "operation":"graph_search", "instance_id":root.instance_id,
        "query":"origin","space_ids":[profile.space_id()]
    }))?;
    let runtime = Arc::new(Runtime {
        store,
        profiles: vec![profile],
        calls: AtomicUsize::new(0),
        fault: Fault::None,
    });
    let agent: Arc<dyn ConversationAgent> = Arc::clone(&runtime) as _;
    let api =
        api.with_embeddings(Arc::clone(&runtime) as _, Arc::downgrade(&agent));
    let context = QueryContext::default();
    let hits = api.query(&actor(&context), &installation, query).await?;
    assert_eq!(hits.as_array().map(Vec::len), Some(33));
    assert_eq!(runtime.calls.load(Ordering::SeqCst), 3);
    Ok(())
}

#[tokio::test]
async fn only_current_authorized_ranked_references_escape() -> Result<()> {
    let installation = install();
    let mut root = item(&installation);
    root.body.fields.insert("secret".into(), json!("sensitive"));
    let peer = item(&installation);
    let mut edge = item(&installation);
    edge.definition.symbol = "Link".into();
    edge.definition.kind = "relation".into();
    edge.body
        .roles
        .insert("source".into(), vec![root.instance_id.clone()]);
    edge.body
        .roles
        .insert("target".into(), vec![peer.instance_id.clone()]);
    let context = QueryContext::default();
    for (fault, expected_calls) in [
        (Fault::None, 4),
        (Fault::WrongEncoder, 2),
        (Fault::PartialBatch, 2),
        (Fault::RevokeAfterLastBatch, 4),
        (Fault::RevokeRelease, 1),
        (Fault::RevokeSpace, 1),
        (Fault::DenyParticipant, 0),
    ] {
        let (api, store) = service(
            vec![root.clone(), peer.clone(), edge.clone()],
            3,
            (fault == Fault::DenyParticipant)
                .then(|| peer.instance_id.clone()),
        );
        let runtime = Arc::new(Runtime {
            store,
            fault,
            calls: AtomicUsize::new(0),
            profiles: vec![
                fixture_profile(1024, "v1")?,
                fixture_profile(1024, "v2")?,
            ],
        });
        let agent: Arc<dyn ConversationAgent> = Arc::clone(&runtime) as _;
        let api = api.with_embeddings(
            Arc::clone(&runtime) as _,
            Arc::downgrade(&agent),
        );
        let spaces: Vec<_> = runtime
            .profiles
            .iter()
            .map(EmbeddingProfile::space_id)
            .collect();
        let query = serde_json::from_value(json!({
            "operation":"graph_search", "instance_id":root.instance_id,
            "query":"origin","space_ids":spaces,"limit":2
        }))?;
        let result = api.query(&actor(&context), &installation, query).await;
        assert_eq!(runtime.calls.load(Ordering::SeqCst), expected_calls);
        if fault == Fault::None {
            assert_eq!(
                result?,
                json!([
                    {"instance_id":root.instance_id,"revision":1,"rank":1,"source":"gol_association"},
                    {"instance_id":edge.instance_id,"revision":1,"rank":2,"source":"gol_association"}
                ])
            );
        } else {
            assert!(result.is_err());
        }
    }
    Ok(())
}

#[test]
fn votes_preserve_positions_across_monotone_metric_rescaling() {
    let installation = install();
    let a = item(&installation);
    let b = item(&installation);
    let c = item(&installation);
    let rank = |scale: f64| {
        let mut ballot = Ballot::default();
        ballot.add(vec![(&a, 0.), (&b, 0.1 * scale), (&c, scale)]);
        ballot.add(vec![(&b, 0.), (&c, 1.), (&a, 2.)]);
        ballot.hits(3)
    };
    let hits = rank(0.001);
    assert_eq!(hits, rank(100.));
    assert_eq!(
        hits.pointer("/0/instance_id").and_then(Value::as_str),
        Some(b.instance_id.as_str())
    );
}

#[tokio::test]
async fn selection_requires_every_explicit_space_before_inference()
-> Result<()> {
    let installation = install();
    let root = item(&installation);
    let (api, store) = service(vec![root.clone()], 3, None);
    let mut profiles =
        vec![fixture_profile(1024, "v1")?, fixture_profile(1024, "v2")?];
    profiles.sort_by(|a, b| b.space_id().cmp(a.space_id()));
    let first = profiles.first().context("missing profile")?.clone();
    let runtime = Arc::new(Runtime {
        store,
        profiles,
        calls: AtomicUsize::new(0),
        fault: Fault::None,
    });
    let agent: Arc<dyn ConversationAgent> = Arc::clone(&runtime) as _;
    let api =
        api.with_embeddings(Arc::clone(&runtime) as _, Arc::downgrade(&agent));
    let context = QueryContext::default();
    let user = actor(&context);
    assert_eq!(
        api.model_embedding_profile(&user, &installation).await?,
        first
    );
    let id = first.space_id();
    let request = json!({"operation":"graph_search","instance_id":root.instance_id,"query":"origin"});
    assert!(serde_json::from_value::<Query>(request.clone()).is_err());
    for spaces in [
        json!([]),
        json!([id, id]),
        json!([id, "a".repeat(64)]),
        json!([id, id, id]),
    ] {
        let mut wire = request.clone();
        wire.as_object_mut()
            .context("missing object")?
            .insert("space_ids".into(), spaces);
        assert!(
            api.query(&user, &installation, serde_json::from_value(wire)?)
                .await
                .is_err()
        );
    }
    assert_eq!(runtime.calls.load(Ordering::SeqCst), 0);
    Ok(())
}
