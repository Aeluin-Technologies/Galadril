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
        index.artifact_sha256(),
        None
    ));
    assert!(!profile.verify_execution(
        true,
        index.execution_id(),
        index.artifact_sha256(),
        None
    ));
    assert!(!profile.verify_execution(
        false,
        index.execution_id(),
        profile.query().artifact_sha256(),
        None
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
    assert!(visible.operator_catalog);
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

#[tokio::test]
async fn every_model_profile_supersedes_operator_file_approvals() -> Result<()>
{
    let approval = manifest(&[serde_json::from_str(GOLDEN)?])?;
    let empty = json!({
        "version":1,"definitions":[],"deployments":[],"connections":[],"bindings":[]
    });
    let generation = json!({
        "version":1,
        "definitions":[{
            "id":"chat","model":"tiny","capabilities":["generation"],"modalities":["text"],
            "input_schema":"messages.v1","output_schema":"completion.v1","max_batch":1,
            "context":1024,"streaming":false,"partition":"none","composition":"single"
        }],
        "connections":[{
            "id":"api","provider":"example","protocol":"openai_chat","auth":"bearer",
            "endpoint":"https://models.example.org/v1","credential":"9503b2cc-80a3-4f34-9b26-9c2c37b85731"
        }],
        "deployments":[{
            "id":"primary","definition":"chat","revision":"v1","available":true,
            "target":{"kind":"remote","connection":"api"}
        }],
        "bindings":[{"capability":"generation","deployment":"primary"}]
    });
    for candidate in [empty, generation] {
        for platform in [false, true] {
            let registry = Arc::new(
                Registry::new(memory::MemoryStore::default())
                    .with_embedding_catalog(EmbeddingCatalog::parse(
                        &approval,
                    )?),
            );
            let tenant = registry.put_tenant("tenant_a").await?;
            let profile = serde_json::from_value(candidate.clone())?;
            if platform {
                registry.put_platform_models(None, profile, "owner").await?;
            } else {
                registry
                    .put_tenant_models(
                        "tenant_a",
                        &tenant.head_revision_id,
                        profile,
                        "admin",
                    )
                    .await?;
            }
            let service =
                RegistryGrpc::new(registry).with_gateway_key(&[7; 32])?;
            let mut request = Request::new(ListEmbeddingProfilesRequest {
                tenant_id: "tenant_a".into(),
            });
            request
                .metadata_mut()
                .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
            let response =
                service.list_embedding_profiles(request).await?.into_inner();
            assert!(!response.operator_catalog);
            assert!(response.profiles_json.is_empty());
        }
    }
    Ok(())
}

#[test]
fn remote_declarations_are_never_weight_evidence() -> Result<()> {
    let mut profile: Value = serde_json::from_str(GOLDEN)?;
    let fields = profile.as_object_mut().context("profile")?;
    fields.remove("space_id");
    fields.insert("version".to_owned(), json!(2));
    let query = fields
        .get_mut("query")
        .and_then(Value::as_object_mut)
        .context("query")?;
    query.remove("artifact_sha256");
    query.remove("execution_id");
    query.insert("remote_identity_sha256".to_owned(), json!("e".repeat(64)));
    let execution_id = canonical_sha256(&json!(query))?;
    query.insert("execution_id".to_owned(), json!(execution_id));
    let space_id = canonical_sha256(&json!(fields))?;
    fields.insert("space_id".to_owned(), json!(space_id));
    let remote: EmbeddingProfile = serde_json::from_value(profile.clone())?;
    assert_eq!(remote.query().artifact_sha256(), None);
    assert_eq!(
        remote.query().remote_identity_sha256(),
        Some("e".repeat(64).as_str())
    );
    assert!(!remote.verify_execution(
        true,
        &execution_id,
        Some(&"e".repeat(64)),
        None
    ));
    assert!(remote.verify_execution(
        true,
        &execution_id,
        None,
        Some(&"e".repeat(64))
    ));
    assert_eq!(serde_json::to_value(remote)?, profile);
    Ok(())
}
