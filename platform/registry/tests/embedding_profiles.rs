//! Golden cross-language identity and live operator approval boundaries.

use std::sync::Arc;

use anyhow::{Context, Result};
use galadril_registry::domain::Registry;
use galadril_registry::domain::embedding::{
    EmbeddingCatalog, EmbeddingProfile, canonical_sha256,
};
use galadril_registry::grpc::RegistryGrpc;
use galadril_registry::proto::ListEmbeddingProfilesRequest;
use galadril_registry::proto::registry_server::Registry as RegistryRpc;
use serde_json::{Value, json};
use tonic::{Code, Request};

#[path = "support/memory.rs"]
mod memory;

const GOLDEN: &str =
    include_str!("../../pipeline/tests/fixtures/embedding_profile.json");

#[test]
fn independently_pinned_asymmetric_encoders_share_an_explicit_space()
-> Result<()> {
    let profile: EmbeddingProfile = serde_json::from_str(GOLDEN)?;
    assert_eq!(
        profile.space_id(),
        "fffa88a6d59ac70bd6949602b6317ede28fc1b774dfafa6a7798ba76f0caeba1"
    );
    assert_eq!(profile.dimension(), 1024);
    assert_eq!(profile.metric(), "cosine");
    let index = profile.index();
    assert_eq!(index.modalities(), ["image", "text"]);
    assert_eq!(profile.query().modalities(), ["text"]);
    assert_ne!(profile.query().model(), index.model());
    assert!(profile.verify_execution(
        false,
        index.execution_id(),
        index.artifact_sha256()
    ));
    assert!(!profile.verify_execution(
        true,
        index.execution_id(),
        index.artifact_sha256()
    ));
    assert!(!profile.verify_execution(
        false,
        index.execution_id(),
        profile.query().artifact_sha256()
    ));
    assert_eq!(
        serde_json::to_value(profile)?,
        serde_json::from_str::<Value>(GOLDEN)?
    );
    Ok(())
}

#[test]
fn drift_cannot_reuse_an_execution_or_space() -> Result<()> {
    for (field, change) in [
        ("/query/instruction", json!("different")),
        ("/index/revision", json!("1.0.1")),
        ("/query/model", json!("other")),
        ("/query/tokenizer", json!("different")),
        ("/index/parameters/precision", json!("int8")),
        ("/query/pooling", json!("mean")),
        ("/query/artifact_sha256", json!("a".repeat(64))),
        ("/index/modalities", json!(["text"])),
        ("/index/normalization", json!("unsupported")),
        ("/index/preprocessing", json!("different")),
        ("/dimension", json!(768)),
        ("/version", json!(2)),
        ("/metric", json!("l2")),
    ] {
        let mut profile: Value = serde_json::from_str(GOLDEN)?;
        *profile.pointer_mut(field).context("fixture field")? = change;
        assert!(serde_json::from_value::<EmbeddingProfile>(profile).is_err());
    }
    Ok(())
}

#[test]
fn ambiguous_parameters_cannot_be_approved() {
    let duplicate = GOLDEN.replacen(
        r#""precision": "bf16""#,
        r#""precision":"int8","precision":"bf16""#,
        1,
    );
    assert!(serde_json::from_str::<EmbeddingProfile>(&duplicate).is_err());
}

#[test]
fn any_single_nibble_change_breaks_the_identity_chain() -> Result<()> {
    let golden: Value = serde_json::from_str(GOLDEN)?;
    for path in [
        "/space_id",
        "/query/execution_id",
        "/index/execution_id",
        "/query/artifact_sha256",
        "/index/artifact_sha256",
    ] {
        let pin = golden
            .pointer(path)
            .and_then(Value::as_str)
            .context("pin")?;
        for (position, digit) in pin.char_indices() {
            let mut changed = pin.to_owned();
            changed.replace_range(
                position..position + digit.len_utf8(),
                if digit == '0' { "1" } else { "0" },
            );
            let mut candidate = golden.clone();
            *candidate.pointer_mut(path).context("pin")? =
                Value::String(changed);
            assert!(
                serde_json::from_value::<EmbeddingProfile>(candidate).is_err()
            );
        }
    }
    Ok(())
}

fn manifest(profiles: &[Value]) -> Result<Vec<u8>> {
    Ok(serde_json::to_vec(&json!({"version":1,"tenants":[
        {"tenant_id":"tenant_a","profiles":profiles}
    ]}))?)
}

#[test]
fn independent_spaces_can_coexist_but_duplicates_are_rejected() -> Result<()> {
    let first: Value = serde_json::from_str(GOLDEN)?;
    let mut second = first.clone();
    let fields = second.as_object_mut().context("fixture object")?;
    fields.remove("space_id");
    fields.insert("metric".to_owned(), json!("l2"));
    let id = canonical_sha256(&second)?;
    second
        .as_object_mut()
        .context("fixture object")?
        .insert("space_id".to_owned(), json!(id));
    let approved =
        EmbeddingCatalog::parse(&manifest(&[first.clone(), second])?)?;
    assert_eq!(approved.for_tenant("tenant_a").len(), 2);
    assert!(approved.for_tenant("tenant_b").is_empty());
    assert!(
        EmbeddingCatalog::parse(&manifest(&[first.clone(), first])?).is_err()
    );
    assert!(
        EmbeddingCatalog::default()
            .for_tenant("tenant_a")
            .is_empty()
    );
    Ok(())
}

#[tokio::test]
async fn only_the_gateway_can_resolve_approved_profiles_for_an_existing_tenant()
-> Result<()> {
    let registry = Arc::new(
        Registry::new(memory::MemoryStore::default()).with_embedding_catalog(
            EmbeddingCatalog::parse(&manifest(&[serde_json::from_str(
                GOLDEN,
            )?])?)?,
        ),
    );
    let service =
        RegistryGrpc::new(Arc::clone(&registry)).with_gateway_key(&[7; 32])?;
    let request = |tenant: &str| {
        Request::new(ListEmbeddingProfilesRequest {
            tenant_id: tenant.into(),
        })
    };
    let admitted = |tenant: &str| -> Result<_> {
        let mut rpc = request(tenant);
        rpc.metadata_mut()
            .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
        Ok(rpc)
    };
    assert_eq!(
        service
            .list_embedding_profiles(request("tenant_a"))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    assert!(
        service
            .list_embedding_profiles(admitted("tenant_a")?)
            .await?
            .into_inner()
            .profiles_json
            .is_empty()
    );
    registry.put_tenant("tenant_a").await?;
    registry.put_tenant("tenant_b").await?;
    let visible = service
        .list_embedding_profiles(admitted("tenant_a")?)
        .await?
        .into_inner();
    assert_eq!(visible.tenant_id, "tenant_a");
    assert_eq!(visible.profiles_json.len(), 1);
    assert!(
        service
            .list_embedding_profiles(admitted("tenant_b")?)
            .await?
            .into_inner()
            .profiles_json
            .is_empty()
    );
    assert!(
        service
            .list_embedding_profiles(admitted("../tenant_a")?)
            .await
            .is_err()
    );
    registry.delete_tenant("tenant_a", "tenant_a").await?;
    assert!(
        service
            .list_embedding_profiles(admitted("tenant_a")?)
            .await?
            .into_inner()
            .profiles_json
            .is_empty()
    );
    Ok(())
}
