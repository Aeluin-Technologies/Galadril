//! Exercise the real GOL compiler, RustFS active manifest and tenant release
//! CAS.

use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use galadril_ontology::SymbolRef;
use galadril_registry::capabilities::ExecutableCapabilityCatalog;
use galadril_registry::domain::{PutPipeline, Registry};
use galadril_registry::gol::{GolFile, registered_external_types};
use galadril_registry::gol_service::{
    GolCompileApproval, GolPublicationConfig, MetadataProvisioner,
    SaveGolOntology,
};
use galadril_registry::grpc::RegistryGrpc;
use galadril_registry::proto::registry_server::Registry as RegistryRpc;
use galadril_registry::proto::{
    ExecutableCapabilityResolution, ExecutableCapabilityState,
    ResolveExecutableCapabilityRequest,
    SetExecutableCapabilityActivationRequest,
};
use galadril_registry::state::GolBindingRecord;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

#[path = "support/memory.rs"]
mod memory;
#[path = "support/rustfs.rs"]
mod rustfs;

/// Tenant owning the release and its credentials.
pub const TENANT: &str = "tenant_a";
const ONTOLOGY: &str = "fixture.linkage";
/// GOL authority required by both executable capabilities.
pub const ANCHOR: &str = "fixture.linkage::Sample";
const FIRST: &str = "capture.algorithm.acquire";
const SECOND: &str = "review.algorithm.inspect";
const VERSION: &str = "1.0.0";
const SOURCE: &str = r#"
ontology fixture.linkage version "1.0.0" {
    entity Sample { field observations: String; }
    access Sample {
        resource: "gol_resource";
        permission read_access { relation: "mailbox_owner"; cedar: "Gol::Action::\"read\""; }
        permission write_access { relation: "write"; cedar: "Gol::Action::\"write\""; }
        permission describe { relation: "describe"; cedar: "Gol::Action::\"describe\""; }
        permission transfer { relation: "mailbox_owner_transfer"; cedar: "Gol::Action::\"transfer\""; }
        permission execute { relation: "execute"; cedar: "Gol::Action::\"execute\""; }
    }
    rules Paths on Sample {
        domain Node = A | B | C;
        input Edge(Node, Node);
        output Reach(Node, Node);
        rule seed: Reach(?x, ?y) :- Edge(?x, ?y);
        rule step: Reach(?x, ?z) :- Reach(?x, ?y), Edge(?y, ?z);
    }
    types Signals on Sample {
        module fixture.linkage version "1.0.0";
        refine Percent = i64[0..100] @label(Public) @requires(transfer);
    }
    composition Steps on Sample {
        plugin capture version "1.0.0";
        plugin review version "1.0.0";
        source data.raw: Percent version "1.0.0" label Public requires transfer;
        port algorithm_results.first: Percent version "1.0.0" label Public requires transfer;
        port algorithm_results.second: Percent version "1.0.0" label Public requires transfer;
        action capture.acquire uses capture.algorithm.acquire at kafka for pipeline_dispatch label Public requires transfer;
        action review.inspect uses review.algorithm.inspect at kafka for pipeline_dispatch label Public requires transfer;
        read capture.acquire from data.raw as Percent version "1.0.0";
        write capture.acquire to algorithm_results.first as Percent version "1.0.0";
        read review.inspect from data.raw as Percent version "1.0.0";
        write review.inspect to algorithm_results.second as Percent version "1.0.0";
        pipeline chain = capture.acquire -> review.inspect;
    }
}
"#;

type Store = memory::MemoryStore;

struct Metadata;
#[async_trait::async_trait]
impl MetadataProvisioner for Metadata {
    async fn provision(
        &self,
        tenant: &str,
        ontology: &str,
        author: &str,
        candidates: &[SymbolRef],
    ) -> Result<()> {
        ensure!(
            tenant == TENANT &&
                ontology == ONTOLOGY &&
                author == "alice" &&
                !candidates.is_empty()
        );
        Ok(())
    }
}

/// The approved capabilities either share a source or pass a typed value.
#[derive(Clone, Copy, Eq, PartialEq)]
pub enum Wiring {
    /// The second step consumes the original source after a control edge.
    Control,
    /// The second step consumes the sole output from the first one.
    Parent,
}

impl Wiring {
    fn source(self) -> String {
        match self {
            Self::Control => SOURCE.to_owned(),
            Self::Parent => SOURCE
                .replace(
                    "read review.inspect from data.raw",
                    "read review.inspect from algorithm_results.first",
                )
                .replace(
                    r#"Percent version "1.0.0""#,
                    r#"Percent version "2.0.0""#,
                ),
        }
    }
}

fn approval_document(
    source: &str,
    output: &str,
    wiring: Wiring,
) -> Result<Value> {
    let mut digest = Sha256::new();
    for field in ["contract.gol", source] {
        digest.update(u64::try_from(field.len())?.to_le_bytes());
        digest.update(field.as_bytes());
    }
    let pin = json!({"ontology_id":ONTOLOGY, "source_sha256":format!("{:x}", digest.finalize())});
    let approval = |id: &str, key: &str| {
        let artifact = if id == FIRST { "a" } else { "b" };
        let version = if wiring == Wiring::Parent { 2 } else { 1 };
        let path = if wiring == Wiring::Parent && id == SECOND {
            "algorithm_results.first"
        } else {
            "data.raw"
        };
        json!({
            "capability_id":id,"capability_version":VERSION,
            "capability_binding":{
                "artifact_sha256":artifact.repeat(64),"projection_version":version,
                "input_path":path,"output_key":key
            },
            "composition_binding":pin
        })
    };
    let mut second = approval(SECOND, output);
    second.as_object_mut().context("missing approval")?.insert("marketplace".into(),json!({
        "name":"Review","description":"Review sample","publisher":"Test","origin":"official",
        "installation":{"version":1,"inputs":[],"outputs":[],"dependencies":[{"capabilityId":FIRST,"version":VERSION}]}
    }));
    Ok(json!({"capabilities":[approval(FIRST,"first"), second]}))
}

fn catalog(
    source: &str,
    output: &str,
    wiring: Wiring,
) -> Result<ExecutableCapabilityCatalog> {
    ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
        &approval_document(source, output, wiring)?,
    )?)
}

fn registry(
    store: Store,
    client: aws_sdk_s3::Client,
    catalog: ExecutableCapabilityCatalog,
) -> Result<Arc<Registry<Store>>> {
    let config = GolPublicationConfig::new(
        client,
        rustfs::BUCKET,
        serde_json::from_str(include_str!(
            "../../../infrastructure/gol/authorities.json"
        ))?,
        registered_external_types()?,
        Arc::new(Metadata),
    )?;
    Ok(Arc::new(
        Registry::new(store)
            .with_gol(config)
            .with_executable_capability_catalog(catalog),
    ))
}

async fn publish(
    registry: &Registry<Store>,
    source: &str,
    head: Option<&str>,
    generation: Option<&str>,
) -> Result<String> {
    let draft = registry
        .save_gol_ontology(SaveGolOntology {
            tenant_id: TENANT,
            ontology_id: ONTOLOGY,
            display_name: "Sample",
            files: vec![GolFile {
                path: "contract.gol".into(),
                text: source.to_owned(),
            }],
            author: "alice",
            expected_revision: head,
            origin: None,
        })
        .await?;
    let revision = &draft.summary.source_revision;
    let preview = registry
        .preview_gol_dependencies(TENANT, ONTOLOGY, revision, &[])
        .await?;
    let approval = GolCompileApproval {
        approved_owners: vec![],
        plan_pin: preview.plan_pin.context("missing pin")?,
    };
    let validation = registry
        .validate_gol_ontology(TENANT, ONTOLOGY, revision, &approval)
        .await?;
    ensure!(validation.status == "valid", "{:?}", validation.diagnostics);
    Ok(registry
        .publish_gol_ontology(
            TENANT, ONTOLOGY, revision, generation, "alice", &approval,
        )
        .await?
        .generation)
}

fn request<T>(body: T) -> Result<tonic::Request<T>> {
    let mut request = tonic::Request::new(body);
    request
        .metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    Ok(request)
}

async fn resolve(
    grpc: &RegistryGrpc<Store>,
    id: &str,
) -> Result<ExecutableCapabilityResolution> {
    Ok(grpc
        .resolve_executable_capability(request(
            ResolveExecutableCapabilityRequest {
                tenant_id: TENANT.into(),
                capability_id: id.into(),
                capability_version: Some(VERSION.into()),
            },
        )?)
        .await?
        .into_inner())
}

async fn transition(
    registry: &Arc<Registry<Store>>,
    id: &str,
    state: ExecutableCapabilityState,
) -> Result<ExecutableCapabilityResolution> {
    let grpc =
        RegistryGrpc::new(Arc::clone(registry)).with_gateway_key(&[7; 32])?;
    let previous = resolve(&grpc, id).await?;
    Ok(grpc
        .set_executable_capability_activation(request(
            SetExecutableCapabilityActivationRequest {
                tenant_id: TENANT.into(),
                capability_id: id.into(),
                capability_version: VERSION.into(),
                desired_state: state.into(),
                expected_activation_revision: previous.activation_revision,
                expected_release_sha256: previous.release_sha256,
                actor_id: "alice".into(),
                ..Default::default()
            },
        )?)
        .await?
        .into_inner())
}

fn pipeline(parent: &str) -> Value {
    let action = |step: &str, id: &str, from: &str| {
        json!({
            "step":step,"type":"algorithm","input_from":[from],"capability_id":id,
            "capability_version":VERSION,"ontology_required":true,"params":{"gol_transfer_symbol_key":ANCHOR}
        })
    };
    json!({"name":"Observe","sources":[{"id":"input","topic":"raw","schema_path":"raw.avsc","match_pattern":".*"}],"pipeline":[
        action("sample",FIRST,"input"),action("decision", SECOND,parent)
    ]})
}

async fn bind(
    registry: &Registry<Store>,
    name: &str,
    parent: &str,
) -> Result<String> {
    let view = registry
        .put_pipeline(PutPipeline {
            tenant_id: TENANT,
            pipeline_id: name,
            name,
            owner_id: "alice",
            author: "alice",
            definition: pipeline(parent),
            message: "Bind immutable effects",
            expected_revision_id: None,
            create_only: true,
        })
        .await?;
    let mut revision = view.head_revision_id;
    for block in ["sample", "decision"] {
        let binding = GolBindingRecord {
            pipeline_id: name.into(),
            block_id: block.into(),
            ontology_id: ONTOLOGY.into(),
            generation: String::new(),
            source_revision: String::new(),
            symbols: vec![ANCHOR.into()],
            updated_at_ms: 0,
        };
        revision = registry.put_binding(TENANT, &revision, binding).await?.1;
    }
    Ok(revision)
}

/// A tenant deployment shared by Registry and the Vision integration suite.
#[derive(Clone)]
pub struct LinkedPair {
    service: Arc<Registry<Store>>,
    /// The exact active Registry revision.
    pub revision: String,
    /// The active RustFS generation of the two contracts.
    pub generation: String,
}

/// Own the RustFS process until the consumer has finished all calls.
pub use rustfs::RustFs as Storage;

impl LinkedPair {
    /// Publish and restart under the exact deployment catalog.
    ///
    /// # Errors
    ///
    /// Fails if RustFS, the compiler, the activation CAS or publication fails.
    pub async fn start() -> Result<(Self, Storage)> {
        Self::with_wiring(Wiring::Control).await
    }

    /// Install a complete publication with one exact operator-selected edge.
    ///
    /// # Errors
    ///
    /// Fails if publication, activation, restart or storage fails.
    pub async fn with_wiring(wiring: Wiring) -> Result<(Self, Storage)> {
        Self::with_catalog(wiring, catalog).await
    }

    async fn with_catalog(
        wiring: Wiring,
        catalog: fn(&str, &str, Wiring) -> Result<ExecutableCapabilityCatalog>,
    ) -> Result<(Self, Storage)> {
        use ExecutableCapabilityState::Active;
        let source = wiring.source();
        let fixture = rustfs::start()
            .await
            .map_err(|error| anyhow::anyhow!("{error}"))?;
        let store = Store::default();
        let service = registry(
            store.clone(),
            fixture.client.clone(),
            catalog(&source, "second", wiring)?,
        )?;
        ensure!(transition(&service, FIRST, Active).await.is_err());
        let generation = publish(&service, &source, None, None).await?;
        ensure!(
            !rustfs::object_keys(&fixture.client)
                .await
                .map_err(|error| anyhow::anyhow!("{error}"))?
                .is_empty()
        );
        let mismatched = registry(
            store.clone(),
            rustfs::client(&fixture.endpoint),
            catalog(&source, "other", wiring)?,
        )?;
        ensure!(transition(&mismatched, FIRST, Active).await.is_err());
        ensure!(transition(&service, SECOND, Active).await.is_err());
        transition(&service, FIRST, Active).await?;
        transition(&service, SECOND, Active).await?;
        let invalid = bind(&service, "invalid", "input").await?;
        ensure!(
            service
                .publish_pipeline(TENANT, "invalid", &invalid)
                .await
                .is_err()
        );
        let revision = bind(&service, "chain", "sample").await?;
        service.publish_pipeline(TENANT, "chain", &revision).await?;
        let restarted = registry(
            store,
            rustfs::client(&fixture.endpoint),
            catalog(&source, "second", wiring)?,
        )?;

        Ok((
            Self {
                service: restarted,
                revision,
                generation,
            },
            fixture,
        ))
    }

    /// Return the exact wire response used by Vision.
    ///
    /// # Errors
    ///
    /// Rejects stale epochs, missing publications and inactive generations.
    pub async fn runtime(&self) -> Result<Vec<u8>> {
        let response = RegistryGrpc::new(Arc::clone(&self.service))
            .get_runtime_pipeline(tonic::Request::new(
                galadril_registry::proto::GetRuntimePipelineRequest {
                    tenant_id: TENANT.into(),
                    pipeline_id: "chain".into(),
                    revision_id: self.revision.clone(),
                },
            ))
            .await?
            .into_inner();
        ensure!(
            response.head_revision_id == self.revision &&
                response.pipeline_id == "chain"
        );
        Ok(response.definition_json)
    }

    /// Return the digest released by the authenticated Gateway RPC.
    ///
    /// # Errors
    ///
    /// Rejects retired publications, unknown steps and untyped bindings.
    pub async fn typed_digest(&self, block: &str) -> Result<String> {
        let grpc = RegistryGrpc::new(Arc::clone(&self.service))
            .with_gateway_key(&[7; 32])?;
        let mut query =
            request(galadril_registry::proto::GetGolBindingRequest {
                tenant_id: TENANT.into(),
                pipeline_id: "chain".into(),
                pipeline_revision_id: self.revision.clone(),
                block_id: block.into(),
            })?;
        query.metadata_mut().insert(
            galadril_registry::grpc::PROJECTION_PROTOCOL,
            "2".parse()?,
        );
        let active = grpc.get_gol_binding(query).await?.into_inner();
        ensure!(active.projection_version == Some(2));
        active
            .projection_publication_sha256
            .context("missing typed publication")
    }

    /// Revoke the upstream capability through Registry's real activation CAS.
    ///
    /// # Errors
    ///
    /// Fails if the fixture no longer owns the selected release.
    pub async fn revoke(&self) -> Result<()> {
        transition(&self.service, FIRST, ExecutableCapabilityState::Revoked)
            .await?;
        Ok(())
    }
}

#[tokio::test]
async fn composition_requires_complete_approvals_and_exact_active_effects()
-> Result<()> {
    use ExecutableCapabilityState::{Active, Revoked};
    use galadril_registry::gol::projection::ProjectionApproval;
    let (
        LinkedPair {
            service: restarted,
            revision,
            generation,
        },
        storage,
    ) = LinkedPair::start().await?;
    let runtime = restarted
        .runtime_pipeline(TENANT, "chain", &revision)
        .await?;
    let profile = serde_json::from_value::<ProjectionApproval>(json!({
        "schema":r#"module fixture.linkage version "1.0.0"; refine Percent = i64[0..100] @label(Public) @requires(transfer);"#,
        "input_port":"Percent","read":"Percent","write":"Percent","output_port":"Percent"
    }))?.compile().context("missing local profile")?;
    let steps = runtime
        .definition
        .get("pipeline")
        .and_then(Value::as_array)
        .context("missing active steps")?;
    assert_eq!(steps.len(), 2);
    for step in steps {
        assert_eq!(
            step.pointer("/capability_binding/projection_version"),
            Some(&json!(2))
        );
        assert_eq!(
            step.pointer("/capability_binding/gol_projection_sha256")
                .and_then(Value::as_str),
            Some(profile.pin())
        );
    }
    assert!(!serde_json::to_string(&runtime.definition)?.contains("Percent"));
    let independent = restarted.put_pipeline(PutPipeline {
        tenant_id: TENANT,
        pipeline_id: "zz_independent",
        name: "Separate",
        owner_id: "alice",
        author: "alice",
        definition: json!({"name":"Separate", "sources":[{"id":"plain"}],
            "pipeline":[{"step":"terminal", "type":"sink", "input_from":["plain"]}]}),
        message: "Publish independent pipeline",
        expected_revision_id: None,
        create_only: true,
    }).await?;
    restarted
        .publish_pipeline(
            TENANT,
            "zz_independent",
            &independent.head_revision_id,
        )
        .await?;
    let visible = restarted.list_published_pipelines(TENANT, 2).await?;
    assert_eq!(visible.len(), 2);

    transition(&restarted, FIRST, Revoked).await?;
    let remaining = restarted.list_published_pipelines(TENANT, 1).await?;
    assert_eq!(remaining.len(), 1);
    assert!(
        remaining
            .first()
            .is_some_and(|view| view.record.pipeline_id == "zz_independent")
    );
    assert!(
        restarted
            .runtime_pipeline(TENANT, "chain", &revision)
            .await
            .is_err()
    );
    let grpc = RegistryGrpc::new(Arc::clone(&restarted))
        .with_gateway_key(&[7; 32])?;
    assert!(resolve(&grpc, SECOND).await?.release.is_none());
    transition(&restarted, FIRST, Active).await?;
    let after_reactivation =
        restarted.list_published_pipelines(TENANT, 2).await?;
    assert_eq!(after_reactivation.len(), 1);
    assert!(
        after_reactivation
            .first()
            .is_some_and(|view| view.record.pipeline_id == "zz_independent")
    );
    assert!(resolve(&grpc, SECOND).await?.release.is_none());
    let head = restarted.gol_workspace(TENANT, ONTOLOGY, None).await?;
    publish(
        &restarted,
        &SOURCE.replace("A | B | C", "A | B | D"),
        Some(&head.summary.source_revision),
        Some(&generation),
    )
    .await?;
    assert!(resolve(&grpc, FIRST).await?.release.is_none());
    drop(storage.container);
    Ok(())
}

/// The live lease must commit to the same bytes consumed by the worker.
#[tokio::test]
async fn typed_publication_requires_exact_protocol_and_pins_runtime_bytes()
-> Result<()> {
    use galadril_registry::grpc::PROJECTION_PROTOCOL;
    use galadril_registry::proto::GetGolBindingRequest;

    let (pair, _storage) = LinkedPair::with_wiring(Wiring::Parent).await?;
    let grpc = RegistryGrpc::new(Arc::clone(&pair.service))
        .with_gateway_key(&[7; 32])?;
    let expected = format!("{:x}", Sha256::digest(pair.runtime().await?));
    let lookup = |versions: &[&str]| -> Result<_> {
        let mut query = request(GetGolBindingRequest {
            tenant_id: TENANT.into(),
            pipeline_id: "chain".into(),
            pipeline_revision_id: pair.revision.clone(),
            block_id: "decision".into(),
        })?;
        for version in versions {
            query
                .metadata_mut()
                .append(PROJECTION_PROTOCOL, version.parse()?);
        }
        Ok(query)
    };
    for headers in [&[][..], &["1"], &["2", "2"], &["2", "1"]] {
        let status = grpc
            .get_gol_binding(lookup(headers)?)
            .await
            .err()
            .context("accepted an unnegotiated typed binding")?;
        assert_eq!(status.code(), tonic::Code::FailedPrecondition);
    }
    let live = grpc.get_gol_binding(lookup(&["2"])?).await?.into_inner();
    assert_eq!(live.projection_version, Some(2));
    assert_eq!(live.projection_publication_sha256, Some(expected));
    pair.revoke().await?;
    ensure!(grpc.get_gol_binding(lookup(&["2"])?).await.is_err());
    Ok(())
}

#[tokio::test]
async fn scientific_reactivation_requires_fresh_dependent_review() -> Result<()>
{
    use ExecutableCapabilityState::Active;

    fn reviewed(
        source: &str,
        output: &str,
        wiring: Wiring,
    ) -> Result<ExecutableCapabilityCatalog> {
        let recipe = json!({
            "format":"gol.science.v1",
            "plugins":[
                {"id":"capture","version":VERSION,"sha256":"a".repeat(64)},
                {"id":"review","version":VERSION,"sha256":"b".repeat(64)}
            ],
            "symbols":[
                {"id":"capture.x","role":"observed","unit":"scalar","frequency":"daily","label":"Public"},
                {"id":"review.y","role":"endogenous","unit":"scalar","frequency":"daily","label":"Public"}
            ],
            "actions":[
                {"id":"capture.acquire","kind":"data","equations":[{"output":"capture.x","expression":[{"value":1.0}]}]},
                {"id":"review.inspect","kind":"structure","equations":[{"output":"review.y","expression":[{"ref":"capture.x"}]}]}
            ]
        }).to_string();
        let compiled = galadril_ontology::scientific::Compilation::compile(
            recipe.as_bytes(),
        )?;
        // Standalone GOL compiler output, independent of Cargo feature
        // unification with Vision’s arbitrary-precision JSON reader.
        ensure!(
            compiled.fingerprint() ==
                "544400075b8c6888f6b4b736fd47d5b7aafab87d07773ada444961a6aaa6732b",
            "Scientific recipe differs from the standalone compiler"
        );
        let mut document = approval_document(source, output, wiring)?;
        for (index, action) in
            ["capture.acquire", "review.inspect"].iter().enumerate()
        {
            let key = action.parse::<galadril_ontology::QualifiedName>()?;
            let step = compiled
                .plan()
                .actions()
                .get(&key)
                .context("missing action")?;
            let release = document
                .pointer_mut(&format!("/capabilities/{index}"))
                .and_then(Value::as_object_mut)
                .context("missing approval")?;
            release.insert("scientific_binding".into(),json!({
                "recipe":recipe,"sha256":compiled.fingerprint(),"action":action,
                "anchor":ANCHOR,"implementation":step.capability,"obligations":step.obligations
            }));
        }
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&document)?)
    }

    let (pair, _storage) =
        LinkedPair::with_catalog(Wiring::Parent, reviewed).await?;
    let runtime = String::from_utf8(pair.runtime().await?)?;
    assert!(!runtime.contains("gol.science.v1"));
    let grpc = RegistryGrpc::new(Arc::clone(&pair.service))
        .with_gateway_key(&[7; 32])?;
    let previous = resolve(&grpc, SECOND)
        .await?
        .activation_revision
        .context("missing active scientific epoch")?;
    pair.revoke().await?;
    let retired = resolve(&grpc, SECOND)
        .await?
        .activation_revision
        .context("missing retired scientific epoch")?;
    assert_ne!(previous, retired);
    assert!(pair.runtime().await.is_err());
    transition(&pair.service, FIRST, Active).await?;
    assert!(resolve(&grpc, SECOND).await?.release.is_none());
    transition(&pair.service, SECOND, Active).await?;
    assert!(resolve(&grpc, SECOND).await?.release.is_some());
    assert!(pair.runtime().await.is_err());
    Ok(())
}
