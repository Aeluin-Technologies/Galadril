//! Exercise the private fixture independently from the OCI workload.

use anyhow::Result;
use serde_json::json;

use crate::journal::{Decision, Entry, Phase};

#[test]
fn pin_evidence_and_attempt_until_publication() -> Result<()> {
    let mut entry = Entry::new(0, json!({"tenant":"lab"}));
    assert!(entry.decide(Phase::Publish, "a").is_err());
    assert_eq!(entry.decide(Phase::Read, "a")?, Decision::Grant);
    assert!(entry.decide(Phase::Published, "a").is_err());
    assert!(entry.decide(Phase::Publish, "b").is_err());
    assert!(entry.decide(Phase::Rejected, "a").is_err());
    assert_eq!(entry.decide(Phase::Publish, "a")?, Decision::Grant);
    assert_eq!(entry.decide(Phase::Published, "a")?, Decision::Grant);
    assert!(entry.decide(Phase::Read, "b").is_err());
    Ok(())
}

#[test]
fn denial_invalid_content_and_dependency_outage_are_distinct() -> Result<()> {
    let mut denied = Entry::new(41, json!({}));
    assert_eq!(denied.decide(Phase::Read, "a")?, Decision::Deny);
    assert!(denied.decide(Phase::Publish, "a").is_err());
    let mut malformed = Entry::new(42, json!({}));
    assert_eq!(malformed.decide(Phase::Read, "a")?, Decision::Grant);
    assert!(malformed.decide(Phase::Publish, "a").is_err());
    assert_eq!(malformed.decide(Phase::Rejected, "a")?, Decision::Grant);
    let mut outage = Entry::new(44, json!({}));
    assert_eq!(outage.decide(Phase::Read, "a")?, Decision::Fail);
    assert!(outage.decide(Phase::Read, "a").is_err());
    assert_eq!(outage.decide(Phase::Read, "b")?, Decision::Grant);
    Ok(())
}

#[test]
fn require_private_credentials_projection_and_exact_storage_facts()
-> Result<()> {
    use std::collections::HashMap;
    use std::sync::Mutex;

    use axum::http::HeaderMap;

    let fixture = crate::Fixture {
        bearer: "Bearer private".into(),
        entries: Mutex::new(HashMap::from([(
            "object".into(),
            Entry::new(1, json!({"object_key":"object", "tenant":"lab"})),
        )])),
    };
    let request = json!({
        "object_key":"object", "tenant":"lab", "phase":"read",
        "attempt_id":"01234567-89ab-4cde-8fed-cba987654321"
    });
    let mut headers = HeaderMap::new();
    headers.insert("authorization", "Bearer private".parse()?);
    assert!(fixture.authorize(&headers, request.clone()).is_none());
    headers.insert("x-galadril-ingestion-contract", "2".parse()?);
    let mut altered = request.clone();
    *altered
        .get_mut("tenant")
        .ok_or_else(|| anyhow::anyhow!("tenant"))? = json!("foreign");
    assert!(fixture.authorize(&headers, altered).is_none());
    headers.insert("authorization", "Bearer invalid".parse()?);
    assert!(fixture.authorize(&headers, request.clone()).is_none());
    headers.insert("authorization", "Bearer private".parse()?);
    assert!(matches!(
        fixture.authorize(&headers, request),
        Some((1, Phase::Read, Decision::Grant))
    ));
    Ok(())
}

#[tokio::test]
async fn only_the_pinned_tenant_can_read_the_fixture_publication() -> Result<()>
{
    use galadril_registry::grpc::registry_client;
    use galadril_registry::proto::{
        ListPublishedPipelinesRequest, ValidateTenantsRequest,
    };
    use tonic::transport::Server;
    use tonic::transport::server::TcpIncoming;

    let listener = TcpIncoming::bind("127.0.0.1:0".parse()?)?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let service =
        Server::builder().add_routes(crate::registry::router().into());
    let task = tokio::spawn(service.serve_with_incoming(listener));
    let mut client = registry_client(&endpoint)?;
    let reply = client
        .validate_tenants(ValidateTenantsRequest {
            tenant_ids: vec!["lab".into()],
        })
        .await?
        .into_inner();
    assert!(reply.tenants.first().is_some_and(|tenant| tenant.exists));
    let pinned = ListPublishedPipelinesRequest {
        tenant_id: "lab".into(),
        limit: 100,
    };
    let reply = client
        .list_published_pipelines(pinned.clone())
        .await?
        .into_inner();
    assert!(reply.pipelines.first().is_some_and(|pipeline| {
        pipeline.head_revision_id == crate::registry::REVISION
    }));
    let pipeline = reply
        .pipelines
        .first()
        .ok_or_else(|| anyhow::anyhow!("pin"))?;
    let definition: serde_json::Value =
        serde_json::from_slice(&pipeline.definition_json)?;
    let receipt = crate::grant(0).0;
    let step = definition.pointer("/pipeline/0/step");
    assert!(step.is_some());
    assert_eq!(receipt.pointer("/binding/block_id"), step);
    assert!(
        client
            .list_published_pipelines(ListPublishedPipelinesRequest {
                tenant_id: "foreign".into(),
                ..pinned
            })
            .await
            .is_err()
    );
    task.abort();
    assert!(matches!(task.await, Err(error) if error.is_cancelled()));
    Ok(())
}
