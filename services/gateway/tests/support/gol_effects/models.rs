//! An operator catalog authorizes only tenants without configured profiles.
use galadril_registry::domain::embedding::EmbeddingCatalog;
use galadril_registry::grpc::registry_client_with_key;
use galadril_registry::storage::RevisionStore as _;

use super::*;
use crate::application::ports::embedding_profiles::{
    EmbeddingProfiles, EmbeddingUse,
};
use crate::application::usecases::embedding::tests::fixture_profile;

#[tokio::test]
async fn incomplete_model_profile_cannot_revive_historical_spaces()
-> Result<()> {
    let store = memory::MemoryStore::default();
    let revision = store.ensure_tenant(TENANT).await?.revision_id;
    let other = "tenant_b";
    store.ensure_tenant(other).await?;
    let profile = fixture_profile(2, "legacy")?;
    let catalog = EmbeddingCatalog::parse(&serde_json::to_vec(&json!({
        "version":1,"tenants":[
            {"tenant_id":TENANT,"profiles":[profile]},
            {"tenant_id":other,"profiles":[profile]}
        ]
    }))?)?;
    let registry =
        Arc::new(Registry::new(store).with_embedding_catalog(catalog));
    let RunningRegistry {
        registry_endpoint,
        shutdown,
        server,
    } = serve_registry(Arc::clone(&registry)).await?;
    let client = registry_client_with_key(&registry_endpoint, &KEY)?;
    let role = EmbeddingUse::Document;
    assert_eq!(client.profiles(TENANT, role).await?, vec![profile.clone()]);
    assert!(client.profiles("missing", role).await.is_err());
    let empty = serde_json::from_value(
        json!({"version":1,"connections":[],"definitions":[],"deployments":[],"bindings":[]}),
    )?;
    registry
        .put_tenant_models(TENANT, &revision, empty, USER)
        .await?;
    assert!(client.profiles(TENANT, role).await?.is_empty());
    assert_eq!(client.profiles(other, role).await?, vec![profile]);
    let empty = serde_json::from_value(
        json!({"version":1,"connections":[],"definitions":[],"deployments":[],"bindings":[]}),
    )?;
    registry.put_platform_models(None, empty, USER).await?;
    assert!(client.profiles(other, role).await?.is_empty());
    let unauthorized =
        registry_client_with_key(&registry_endpoint, &[18; 32])?;
    assert!(unauthorized.profiles(other, role).await.is_err());
    drop(client);
    drop(unauthorized);
    assert!(shutdown.send(()).is_ok());
    server.await??;
    Ok(())
}
