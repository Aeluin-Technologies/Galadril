//! A stored definition cannot substitute for unavailable source readers.

use galadril_registry::proto::PutAnalyticArtifactRequest;
use serde_json::Value;

use super::*;
use crate::application::usecases::gol::analytics::Analysis;

fn dashboard(input: &Value) -> Value {
    json!({
        "version":1,"title":"Hidden title",
        "sources":[{"id":"obs","label":"Records","grain":"sample","input":input}],
        "fields":[{"id":"key","source":"obs","kind":"text","label":"Name"}],
        "measures":[{"id":"n","source":"obs","label":"Count","field":"key","op":"count"}],
        "widgets":[{"id":"pivot","title":"By name","kind":"pivot","rows":["key"],"columns":[],"measures":["n"]}]
    })
}

#[tokio::test]
async fn unavailable_evidence_hides_saved_titles_and_prevents_replay()
-> Result<()> {
    let authority = serde_json::from_str(include_str!(
        "../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, _engine, endpoint) = authority_fixture().await?;
    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    registry.put_tenant(TENANT).await?;
    let RunningRegistry {
        registry_endpoint,
        shutdown,
        server,
    } = serve_registry(registry).await?;
    let service =
        live_service(&storage, authority, &endpoint, &registry_endpoint)
            .await?;
    let result = check_unavailable(&service).await;
    drop(service);
    drop(shutdown);
    server.await??;
    spice.stop().await?;
    storage.container.stop().await?;
    result
}

async fn check_unavailable(service: &GolService) -> Result<()> {
    let context = QueryContext::default();
    let analyze = |action| service.analyze(TENANT, USER, &context, action);
    let inputs = [
        json!({"kind":"events","ids":["x"],"fields":["key"],"start_ms":1,"end_ms":8}),
        json!({"kind":"history","ids":["x"],"fields":["key"],"start_ms":1,"end_ms":8}),
        json!({"kind":"pipeline","pipeline":"p","step":"s","run":"r","fields":["key"]}),
        json!({"kind":"instances","installation":{"capability_id":"c","version":"1","revision":"r","workspace_id":"w"},"ids":["x"],"fields":["key"]}),
        json!({"kind":"causal","ids":["x"],"fields":["key"]}),
    ];
    for (index, input) in inputs.iter().enumerate() {
        let definition = dashboard(input).to_string();
        let id = format!("board_{index}");
        let saved = service
            .registry
            .clone()
            .put_analytic_artifact(PutAnalyticArtifactRequest {
                tenant_id: TENANT.into(),
                actor_id: USER.into(),
                artifact_id: id.clone(),
                definition_json: definition.as_bytes().to_vec(),
                shared: false,
                expected_revision_id: None,
            })
            .await?
            .into_inner();
        for action in [
            Analysis::Get {
                id: id.clone(),
                revision: Some(saved.head_revision_id.clone()),
                known: Some("{}".into()),
            },
            Analysis::Snapshot {
                definition: definition.clone(),
                known: Some(json!({"obs":"a".repeat(64)}).to_string()),
            },
            Analysis::Scope {
                definition: definition.clone(),
                snapshot: "a".repeat(64),
                selection: r#"[{"source":"obs","indices":[0]}]"#.into(),
            },
            Analysis::Save {
                id,
                definition,
                shared: true,
                expected: Some(saved.head_revision_id),
            },
        ] {
            let denied = analyze(action)
                .await
                .err()
                .context("unavailable source was released")?;
            assert!(
                matches!(
                    denied.to_string().as_str(),
                    "Search unavailable" |
                        "Instances unavailable" |
                        "Causal analysis unavailable"
                ),
                "{denied}"
            );
        }
    }
    let listing = analyze(Analysis::List {
        after: None,
        limit: 20,
    })
    .await?;
    assert_eq!(
        serde_json::from_str::<Value>(&listing)?,
        json!({"items":[],"after":null})
    );
    Ok(())
}
