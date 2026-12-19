//! Registry admission, precedence and historical resolution.
use anyhow::{Context, Result};
use galadril_registry::domain::Registry;
use galadril_registry::domain::models::{Capability, ModelProfile, Origin};
use galadril_registry::storage::RevisionStore;
use serde_json::{Value, json};

#[path = "support/memory.rs"]
mod memory;

fn configuration(model: &str, slot: Option<&str>, available: bool) -> Value {
    json!({
        "version": 1,
        "definitions": [{
            "id": "language", "model": model,
            "capabilities": ["generation"], "modalities": ["text"],
            "input_schema": "messages.v1", "output_schema": "completion.v1",
            "max_batch": 8, "context": 8192, "streaming": true,
            "partition": "none", "composition": "single"
        }],
        "connections": [{
            "id": "api", "provider": "example", "protocol": "openai_chat",
            "endpoint": "https://models.example.org/v1", "auth": "bearer",
            "credential": "9503b2cc-80a3-4f34-9b26-9c2c37b85731"
        }],
        "deployments": [{
            "id": "primary", "definition": "language", "revision": "release-1",
            "available": available, "target": {"kind": "remote", "connection": "api"}
        }],
        "bindings": [{"capability": "generation", "slot": slot, "deployment": "primary"}]
    })
}

#[tokio::test]
async fn tenant_overrides_and_immutable_replay() -> Result<()> {
    let store = memory::MemoryStore::default();
    for tenant in ["a", "b", "c"] {
        store.ensure_tenant(tenant).await?;
    }
    let registry = Registry::new(store);
    let initial = "0".repeat(20);
    registry
        .put_platform_models(
            None,
            serde_json::from_value(configuration("base", None, true))?,
            "owner",
        )
        .await?;
    let tenant = registry
        .put_tenant_models(
            "b",
            &initial,
            serde_json::from_value(configuration("second", None, true))?,
            "admin",
        )
        .await?;
    let mut profile = configuration("special", Some("summary"), true);
    for field in ["definitions", "deployments", "bindings"] {
        let mut extra = configuration("third", None, true)
            .get(field)
            .and_then(|v| v.get(0))
            .cloned()
            .context("missing entry")?;
        let item = extra.as_object_mut().context("missing record")?;
        match field {
            "definitions" => {
                item.insert("id".into(), json!("other"));
            },
            "deployments" => {
                item.insert("id".into(), json!("default"));
                item.insert("definition".into(), json!("other"));
            },
            _ => {
                item.insert("deployment".into(), json!("default"));
            },
        }
        profile
            .get_mut(field)
            .and_then(Value::as_array_mut)
            .context("missing list")?
            .push(extra);
    }
    registry
        .put_tenant_models(
            "c",
            &initial,
            serde_json::from_value(profile)?,
            "admin",
        )
        .await?;
    for (tenant_id, slot, expected, origin) in [
        ("a", "summary", "base", Origin::Platform),
        ("b", "summary", "second", Origin::TenantDefault),
        ("c", "summary", "special", Origin::TenantBinding),
        ("c", "other", "third", Origin::TenantDefault),
    ] {
        let run = registry
            .resolve_model(tenant_id, Capability::Generation, slot)
            .await?;
        assert_eq!(run.model(), expected);
        assert_eq!(run.origin(), origin);
        assert!(!serde_json::to_string(&run)?.contains("9503b2cc"));
    }
    let pinned = registry
        .resolve_model("b", Capability::Generation, "summary")
        .await?;
    let disabled: ModelProfile =
        serde_json::from_value(configuration("new", None, false))?;
    assert!(
        registry
            .put_tenant_models("b", &initial, disabled.clone(), "admin")
            .await
            .is_err()
    );
    registry
        .put_tenant_models("b", &tenant, disabled, "admin")
        .await?;
    assert!(
        registry
            .resolve_model("b", Capability::Generation, "summary")
            .await
            .is_err()
    );
    assert!(
        registry
            .resolve_model("b", Capability::Ocr, "summary")
            .await
            .is_err()
    );
    assert!(
        registry
            .resolve_model("missing", Capability::Generation, "summary")
            .await
            .is_err()
    );
    assert_eq!(registry.replay_model("b", &pinned).await?, pinned);
    assert!(registry.replay_model("a", &pinned).await.is_err());
    Ok(())
}

#[test]
fn rejects_ambiguous_or_unsafe_profiles() -> Result<()> {
    for (field, invalid) in [
        ("/bindings/0/deployment", json!("missing")),
        ("/bindings/0/capability", json!("reranking")),
        ("/definitions/0/max_batch", json!(0)),
        ("/connections/0/credential", json!("arbitrary-secret")),
        ("/connections/0/endpoint", json!("http://example.org")),
        (
            "/connections/0/endpoint",
            json!("https://example.org/?key=value"),
        ),
        ("/connections/0/endpoint", json!("https://user@example.org")),
        ("/connections/0/endpoint", json!("https://169.254.169.254")),
        (
            "/connections/0/endpoint",
            json!("https://gateway.default.svc.cluster.local"),
        ),
    ] {
        let mut value = configuration("name", None, true);
        *value.pointer_mut(field).context("field")? = invalid;
        assert!(
            serde_json::from_value::<ModelProfile>(value).is_err(),
            "{field}"
        );
    }
    for field in ["bindings", "connections", "definitions", "deployments"] {
        let mut value = configuration("name", None, true);
        let entries = value
            .get_mut(field)
            .and_then(Value::as_array_mut)
            .context("list")?;
        entries.push(entries.first().context("entry")?.clone());
        assert!(serde_json::from_value::<ModelProfile>(value).is_err());
    }
    Ok(())
}

#[tokio::test]
async fn gateway_resolves_a_verified_encoder_pair_without_disclosing_a_credential_in_provenance()
-> Result<()> {
    check_encoder_pair(false).await?;
    check_encoder_pair(true).await
}

async fn check_encoder_pair(asymmetric: bool) -> Result<()> {
    use std::sync::Arc;

    use galadril_registry::domain::embedding::canonical_sha256;
    use galadril_registry::domain::models::ModelPlan;
    use galadril_registry::grpc::RegistryGrpc;
    use galadril_registry::proto::registry_server::Registry as RegistryRpc;
    use galadril_registry::proto::{
        ListEmbeddingProfilesRequest, ResolveModelRequest,
    };
    use tonic::Request;

    let mut profile = configuration("encoder", None, true);
    let encoder = |model: &str| -> Result<Value> {
        let identity = canonical_sha256(
            &json!({"provider":"example","protocol":"openai_embeddings","endpoint":"https://models.example.org/v1","model":model,"revision":"release-1"}),
        )?;
        let mut encoder = json!({"model":model,"revision":"release-1","remote_identity_sha256":identity,"modalities":["text"],"preprocessing":"native","tokenizer":"native","pooling":"native","normalization":"l2","parameters":{},"instruction":""});
        let digest = canonical_sha256(&encoder)?;
        encoder
            .as_object_mut()
            .context("encoder")?
            .insert("execution_id".into(), json!(digest));
        Ok(encoder)
    };
    let query_model = if asymmetric {
        "query-encoder"
    } else {
        "encoder"
    };
    let mut pair = json!({"version":2,"dimension":1024,"metric":"cosine","index":encoder("encoder")?,"query":encoder(query_model)?});
    let space_id = canonical_sha256(&pair)?;
    pair.as_object_mut()
        .context("space")?
        .insert("space_id".into(), json!(space_id));
    *profile
        .pointer_mut("/connections/0/protocol")
        .context("protocol")? = json!("openai_embeddings");
    *profile
        .pointer_mut("/definitions/0/capabilities")
        .context("capabilities")? = json!(["embedding"]);
    let query_deployment = if asymmetric {
        let mut definition = profile
            .pointer("/definitions/0")
            .context("definition")?
            .clone();
        *definition.get_mut("id").context("id")? = json!("query");
        *definition.get_mut("model").context("model")? = json!(query_model);
        profile
            .get_mut("definitions")
            .and_then(Value::as_array_mut)
            .context("definitions")?
            .push(definition);
        profile.get_mut("deployments").and_then(Value::as_array_mut).context("deployments")?.push(json!({
            "id":"query","definition":"query","revision":"release-1","available":true,
            "target":{"kind":"remote","connection":"api"}
        }));
        "query"
    } else {
        "primary"
    };
    *profile.pointer_mut("/bindings/0").context("binding")? = json!({"capability":"embedding","deployment":"primary","query_deployment":query_deployment,"embedding_profile":pair});
    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    registry.put_tenant("tenant_a").await?;
    registry
        .put_platform_models(
            None,
            serde_json::from_value(profile.clone())?,
            "owner",
        )
        .await?;
    registry.put_tenant("tenant_b").await?;
    let service =
        RegistryGrpc::new(Arc::clone(&registry)).with_gateway_key(&[7; 32])?;
    let mut req = Request::new(ResolveModelRequest {
        tenant_id: "tenant_a".into(),
        capability: "embedding".into(),
        slot: "search".into(),
    });
    req.metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    let data = service.resolve_model(req).await?.into_inner();
    let plan: ModelPlan = serde_json::from_slice(&data.execution_json)?;
    let query = plan.query.context("query")?.execution;
    assert_eq!(query.execution_id, plan.execution.execution_id);
    assert_eq!(query.model(), query_model);
    assert_eq!(
        registry.replay_model("tenant_a", &plan.execution).await?,
        plan.execution
    );
    assert_eq!(registry.replay_model("tenant_a", &query).await?, query);
    assert!(registry.replay_model("tenant_b", &query).await.is_err());
    let mut altered = query;
    altered.deployment = "other".into();
    assert!(registry.replay_model("tenant_a", &altered).await.is_err());
    assert!(!serde_json::to_string(&plan.execution)?.contains("9503b2cc"));
    assert_eq!(
        plan.embedding_profile.context("space")?.space_id(),
        space_id
    );
    let mut list = Request::new(ListEmbeddingProfilesRequest {
        tenant_id: "tenant_a".into(),
    });
    list.metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    let profiles = service.list_embedding_profiles(list).await?.into_inner();
    assert!(!profiles.operator_catalog);
    assert_eq!(profiles.profiles_json.len(), 1);
    assert_eq!(
        serde_json::from_slice::<Value>(
            profiles.profiles_json.first().context("profile")?
        )?,
        pair
    );
    *profile
        .pointer_mut("/connections/0/endpoint")
        .context("endpoint")? = json!("https://changed.example.org/v1");
    assert!(serde_json::from_value::<ModelProfile>(profile).is_err());
    Ok(())
}

#[tokio::test]
async fn only_profile_changes_advance_the_execution_pin() -> Result<()> {
    let store = memory::MemoryStore::default();
    let head = store.ensure_tenant("a").await?.revision_id;
    let registry = Registry::new(store.clone());
    let first = registry
        .put_tenant_models(
            "a",
            &head,
            serde_json::from_value(configuration("initial", None, true))?,
            "admin",
        )
        .await?;
    let old = registry
        .resolve_model("a", Capability::Generation, "summary")
        .await?;
    let catalog = store.load("a", None).await?;
    let moved = store
        .commit(
            "a",
            &first,
            &catalog.state,
            "author",
            "Unrelated pipeline update",
        )
        .await?;
    let same = registry
        .resolve_model("a", Capability::Generation, "summary")
        .await?;
    assert_eq!(same.profile_revision, first);
    assert_ne!(same.execution_id, old.execution_id);
    let next = registry
        .put_tenant_models(
            "a",
            &moved,
            serde_json::from_value(configuration("updated", None, true))?,
            "admin",
        )
        .await?;
    let new = registry
        .resolve_model("a", Capability::Generation, "summary")
        .await?;
    assert_eq!(new.profile_revision, next);
    assert_eq!(new.model(), "updated");
    assert_eq!(registry.replay_model("a", &old).await?, old);
    let mut forged = old;
    forged.profile_revision = moved;
    assert!(registry.replay_model("a", &forged).await.is_err());
    Ok(())
}

#[tokio::test]
async fn tenant_erasure_blocks_artifact_publication_until_finished()
-> Result<()> {
    use std::sync::Arc;

    use galadril_registry::application::ports::models::ModelArtifacts;
    use galadril_registry::domain::models::LocalDeployment;

    struct PendingPurge;

    #[async_trait::async_trait]
    impl ModelArtifacts for PendingPurge {
        async fn purge(&self, _: &str) -> Result<()> {
            std::future::pending().await
        }

        async fn install(
            &self,
            _: Option<&str>,
            _: LocalDeployment<'_>,
        ) -> Result<()> {
            Ok(())
        }
    }

    let store = memory::MemoryStore::default();
    let head = store.ensure_tenant("a").await?.revision_id;
    let registry = Registry::new(store.clone())
        .with_model_artifacts(Arc::new(PendingPurge));
    let mut profile = configuration("local", None, true);
    *profile
        .pointer_mut("/definitions/0/capabilities")
        .context("capabilities")? = json!(["reranking"]);
    *profile
        .pointer_mut("/bindings/0/capability")
        .context("binding")? = json!("reranking");
    *profile
        .pointer_mut("/deployments/0/target")
        .context("target")? = json!({
        "kind":"ray","runtime":"qwen-reranker","cpus":2,"gpus":0,
        "artifact":{"version":"v1","license":"Apache-2.0","weights":"a".repeat(64),
        "tokenizer":"b".repeat(64),"preprocessing":"c".repeat(64)}
    });
    let profile: ModelProfile = serde_json::from_value(profile)?;
    tokio::select! {
        biased;
        _ = registry.delete_tenant("a", "a") => anyhow::bail!("unexpected erasure"),
        result = registry.put_tenant_models("a", &head, profile.clone(), "admin") => {
            assert!(result.is_err());
        }
    }
    assert_eq!(store.load("a", None).await?.revision_id, head);
    registry
        .put_tenant_models("a", &head, profile, "admin")
        .await?;
    Ok(())
}

#[tokio::test]
async fn only_absent_bindings_return_not_found() -> Result<()> {
    use std::sync::Arc;

    use galadril_registry::grpc::RegistryGrpc;
    use galadril_registry::proto::ResolveModelRequest;
    use galadril_registry::proto::registry_server::Registry as _;
    use tonic::{Code, Request, Status};

    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    registry.put_tenant("tenant_a").await?;
    let service =
        RegistryGrpc::new(Arc::clone(&registry)).with_gateway_key(&[7; 32])?;
    let resolve = |tenant: &str, capability: &str, slot: &str| {
        let mut req = Request::new(ResolveModelRequest {
            tenant_id: tenant.into(),
            capability: capability.into(),
            slot: slot.into(),
        });
        req.metadata_mut()
            .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
        Ok::<_, anyhow::Error>(req)
    };
    for (tenant, capability, slot, expected) in [
        (
            "tenant_a",
            "embedding",
            "document.embedding",
            Code::NotFound,
        ),
        ("tenant_a", "embedding", "../bad", Code::InvalidArgument),
        (
            "unknown",
            "embedding",
            "entity.embedding",
            Code::FailedPrecondition,
        ),
    ] {
        let err: Status = service
            .resolve_model(resolve(tenant, capability, slot)?)
            .await
            .err()
            .context("missing model resolved")?;
        assert_eq!(err.code(), expected);
    }
    registry
        .put_platform_models(
            None,
            serde_json::from_value(configuration("disabled", None, false))?,
            "owner",
        )
        .await?;
    for (capability, expected) in [
        ("embedding", Code::NotFound),
        ("generation", Code::FailedPrecondition),
    ] {
        let err = service
            .resolve_model(resolve("tenant_a", capability, "summary")?)
            .await
            .err()
            .context("unavailable binding resolved")?;
        assert_eq!(err.code(), expected);
    }
    Ok(())
}

#[tokio::test]
async fn provider_names_do_not_change_logical_ids_or_local_paths() -> Result<()>
{
    let model = "ft:gpt-4o-mini-2024-07-18:example::version";
    let registry = Registry::new(memory::MemoryStore::default());
    let tenant = registry.put_tenant("tenant_a").await?;
    let profile = configuration(model, None, true);
    registry
        .put_tenant_models(
            "tenant_a",
            &tenant.head_revision_id,
            serde_json::from_value(profile.clone())?,
            "admin",
        )
        .await?;
    let receipt = registry
        .resolve_model("tenant_a", Capability::Generation, "summary")
        .await?;
    assert_eq!(receipt.model(), model);

    for invalid in [
        "",
        "/model",
        "model/",
        "dir//model",
        "dir/../model",
        "https://models.example.org/name",
        "a?b",
        "a@b",
        "a b",
        "a\\b",
    ] {
        assert!(
            serde_json::from_value::<ModelProfile>(configuration(
                invalid, None, true
            ))
            .is_err(),
            "{invalid}"
        );
    }
    assert!(
        serde_json::from_value::<ModelProfile>(configuration(
            &"x".repeat(257),
            None,
            true
        ))
        .is_err()
    );
    for path in [
        "/definitions/0/id",
        "/deployments/0/id",
        "/deployments/0/revision",
        "/bindings/0/slot",
        "/connections/0/provider",
    ] {
        let mut candidate = profile.clone();
        *candidate.pointer_mut(path).context("field")? = json!(model);
        assert!(
            serde_json::from_value::<ModelProfile>(candidate).is_err(),
            "{path}"
        );
    }
    let mut local = profile;
    *local
        .pointer_mut("/deployments/0/target")
        .context("target")? = json!({
        "kind":"ray","runtime":"llama-gguf","cpus":2,"gpus":0,
        "artifact":{"version":"v1","license":"Apache-2.0","weights":"a".repeat(64),
        "tokenizer":"b".repeat(64),"preprocessing":"c".repeat(64)}
    });
    assert!(serde_json::from_value::<ModelProfile>(local).is_err());
    Ok(())
}

#[tokio::test]
async fn reranker_identity_tracks_endpoint_but_not_credential_handle()
-> Result<()> {
    let store = memory::MemoryStore::default();
    store.ensure_tenant("a").await?;
    let registry = Registry::new(store);
    let mut revision = "0".repeat(20);
    let mut profile = configuration("ranker", None, true);
    for (field, value) in [
        ("/bindings/0/capability", json!("reranking")),
        ("/definitions/0/capabilities/0", json!("reranking")),
        ("/connections/0/protocol", json!("cohere_rerank")),
    ] {
        *profile.pointer_mut(field).context("missing model field")? = value;
    }
    let mut receipts = Vec::new();
    for (field, value) in [
        ("/connections/0/endpoint", "https://rank.example.org/v1"),
        (
            "/connections/0/credential",
            "ca267cdc-cff6-4b4d-ba3b-8b589660e64e",
        ),
        ("/connections/0/endpoint", "https://second.example.org/v1"),
    ] {
        *profile.pointer_mut(field).context("missing connection")? =
            json!(value);
        revision = registry
            .put_tenant_models(
                "a",
                &revision,
                serde_json::from_value(profile.clone())?,
                "admin",
            )
            .await?;
        receipts.push(
            registry
                .resolve_model(
                    "a",
                    Capability::Reranking,
                    "document.reranking",
                )
                .await?,
        );
    }
    let [first, rotated, replaced] = receipts.as_slice() else {
        anyhow::bail!("missing receipt")
    };
    assert_eq!(first.contract_sha256, rotated.contract_sha256);
    assert_ne!(rotated.contract_sha256, replaced.contract_sha256);
    assert_eq!(&registry.replay_model("a", first).await?, first);
    Ok(())
}

fn private_detector() -> Value {
    json!({
        "version":1,"connections":[],
        "definitions":[{"id":"detector","model":"gliner","capabilities":["scientific"],
            "modalities":["text"],"input_schema":"private-sources","output_schema":"pseudonymized-text",
            "max_batch":1,"context":512,"streaming":false,"partition":"none","composition":"single"}],
        "deployments":[{"id":"isolate","definition":"detector","revision":"v1","available":true,
            "target":{"kind":"private","runtime":"gliner","artifact":{"version":"v1","license":"Apache-2.0",
            "weights":"a".repeat(64),"tokenizer":"b".repeat(64),"preprocessing":"c".repeat(64)}}}],
        "bindings":[{"slot":"document.privacy","capability":"scientific","deployment":"isolate"}]
    })
}

#[test]
fn private_detector_cannot_be_a_default_or_a_ray_workload() -> Result<()> {
    let source = private_detector();
    let profile: ModelProfile = serde_json::from_value(source.clone())?;
    assert!(profile.has_local_deployments());
    for (field, invalid) in [
        ("/definitions/0/streaming", json!(true)),
        ("/bindings/0/slot", Value::Null),
        ("/bindings/0/slot", json!("other")),
        (
            "/definitions/0/capabilities",
            json!(["scientific", "generation"]),
        ),
        ("/definitions/0/modalities", json!(["image"])),
        ("/definitions/0/input_schema", json!("text")),
        ("/definitions/0/output_schema", json!("text")),
        ("/deployments/0/target/runtime", json!("qwen3")),
    ] {
        let mut candidate = source.clone();
        *candidate.pointer_mut(field).context("field")? = invalid;
        assert!(
            serde_json::from_value::<ModelProfile>(candidate).is_err(),
            "{field}"
        );
    }
    let mut candidate = source;
    let target = candidate
        .pointer_mut("/deployments/0/target")
        .and_then(Value::as_object_mut)
        .context("target")?;
    target.insert("cpus".into(), json!(1));
    target.insert("gpus".into(), json!(0));
    assert!(
        serde_json::from_value::<ModelProfile>(candidate.clone()).is_err()
    );
    *candidate
        .pointer_mut("/deployments/0/target/kind")
        .context("target")? = json!("ray");
    *candidate.pointer_mut("/bindings/0/slot").context("slot")? =
        json!("other");
    assert!(
        serde_json::from_value::<ModelProfile>(candidate.clone()).is_err()
    );
    *candidate
        .pointer_mut("/definitions/0/input_schema")
        .context("schema")? = json!("text");
    assert!(serde_json::from_value::<ModelProfile>(candidate).is_err());
    assert!(
        serde_json::from_value::<ModelProfile>(configuration(
            "remote",
            Some("document.privacy"),
            true
        ))
        .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn privacy_bypasses_tenant_defaults_and_requires_operator_admission()
-> Result<()> {
    use std::sync::Arc;

    use galadril_registry::application::ports::models::ModelArtifacts;
    use galadril_registry::domain::models::LocalDeployment;
    struct Operator;
    #[async_trait::async_trait]
    impl ModelArtifacts for Operator {
        async fn purge(&self, _: &str) -> Result<()> {
            Ok(())
        }

        async fn install(
            &self,
            tenant: Option<&str>,
            local: LocalDeployment<'_>,
        ) -> Result<()> {
            assert!(tenant.is_none());
            assert_eq!(local.runtime, "gliner");
            Ok(())
        }
    }
    let store = memory::MemoryStore::default();
    let head = store.ensure_tenant("a").await?.revision_id;
    let registry =
        Registry::new(store).with_model_artifacts(Arc::new(Operator));
    let private: ModelProfile = serde_json::from_value(private_detector())?;
    assert!(
        registry
            .put_tenant_models("a", &head, private.clone(), "admin")
            .await
            .is_err()
    );
    let mut pending = private_detector();
    *pending.get_mut("bindings").context("bindings")? = json!([]);
    let pending: ModelProfile = serde_json::from_value(pending)?;
    assert!(
        registry
            .put_tenant_models("a", &head, pending.clone(), "admin")
            .await
            .is_err()
    );
    let mut ordinary = configuration("ordinary", None, true);
    *ordinary
        .pointer_mut("/bindings/0/capability")
        .context("capability")? = json!("scientific");
    *ordinary
        .pointer_mut("/definitions/0/capabilities")
        .context("capabilities")? = json!(["scientific"]);
    registry
        .put_tenant_models(
            "a",
            &head,
            serde_json::from_value(ordinary)?,
            "admin",
        )
        .await?;
    assert!(
        registry
            .resolve_model("a", Capability::Scientific, "document.privacy")
            .await
            .is_err()
    );
    let revision =
        registry.put_platform_models(None, private, "owner").await?;
    let run = registry
        .resolve_model("a", Capability::Scientific, "document.privacy")
        .await?;
    assert_eq!(run.origin, Origin::Platform);
    assert_eq!(run.provider, "private");
    assert_eq!(run.adapter, "gliner");
    assert!(!run.remote_weights_unverified);
    registry
        .put_platform_models(Some(&revision), pending, "owner")
        .await?;
    assert!(
        registry
            .resolve_model("a", Capability::Scientific, "document.privacy")
            .await
            .is_err()
    );
    assert_eq!(registry.replay_model("a", &run).await?, run);
    assert_eq!(
        registry
            .resolve_model("a", Capability::Scientific, "other")
            .await?
            .model(),
        "ordinary"
    );
    Ok(())
}
