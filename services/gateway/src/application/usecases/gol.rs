//! Admit GOL disclosures through the compiled contract and live authorities.

mod admission;
pub(crate) mod analytics;
mod effect_scope;
mod host;
pub mod ingestion;
pub(crate) mod instances;
mod native_settlement;
mod receipts;
pub(crate) use receipts::EvidencePages;
pub(crate) mod runtime;
mod snapshot;
mod spicedb;

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{File, metadata};
use std::io::Read;
use std::path::Path;
use std::sync::{Arc, OnceLock, RwLock, Weak};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_ontology::archive::remote::{
    Generation, RemoteArchive, RemoteOptions, RemoteStore,
};
use galadril_ontology::authorization::{
    Access, AuthorityRevision, Clearance, Computation, Flow, Instance,
    Operation, Route, SinkKind,
};
use galadril_ontology::export::{
    ExportOptions, ExportRequest, IntegerEncoding, SchemaPart, SchemaProfile,
    SymbolDescription,
};
use galadril_ontology::{
    FieldKind, Name, QualifiedName, Reference, SymbolKind, SymbolRef, TypeRef,
};
use galadril_registry::deployment_file::DeploymentFile;
use galadril_registry::gol::{GolAuthorityConfig, registered_json_mappings};
use galadril_registry::grpc::RegistryClient;
use host::document_delivery::DocumentTransfers;
pub(crate) use host::document_delivery::{
    DocumentReceiveOutcome, DocumentReceiverRequest,
};
pub(crate) use host::validate_scenario_replay;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use super::authorization::{Authorization, Permission, QueryContext};
use super::identity::IdentityService;
use super::instances::InstanceService;
use super::relationship_retry;
use super::search::SearchService;
use crate::application::ports::control_plane_store::{
    GolDisclosure, GolSummary,
};
use crate::application::ports::gol_native_settlements::NativeSettlements;
use crate::application::ports::iam_store::IamStore;

#[cfg(all(test, unix))]
pub(crate) fn exercise_evidence_restart(
    reopen: impl Fn() -> Result<Arc<dyn EvidencePages>>,
) -> Result<()> {
    use galadril_ontology::{Classification, ModuleVersion, Version};
    use receipts::{Dependency, LineageOrigin, ReceiptScope, ReceiptSigner};

    let target: Reference =
        ModuleVersion::new("fixture.lineage".parse()?, Version::new(1, 0, 0))
            .reference("Record".parse()?)
            .into();
    let dependencies = (0..16384_u32)
        .map(|id| Dependency {
            ontology: "fixture.lineage".into(),
            target: host::reference_key(&target),
            instance_id: format!("input_{id}"),
            revision: format!("{:x}", Sha256::digest(id.to_be_bytes())),
            operation: Operation::Read,
        })
        .collect();
    let origin = LineageOrigin {
        issuer: "gateway".into(),
        subject_id: "owner".into(),
        source_object_id: "raw:tenant_a/input".into(),
        source_revision: "etag".into(),
        source_marker: [53; 32],
        pipeline_id: "pipeline".into(),
        pipeline_revision_id: "published".into(),
        producer_block: None,
        pins: BTreeMap::new(),
        handoff: None,
    };
    let scope = ReceiptScope {
        tenant: "tenant_a",
        target: &target,
        instance_id: "study",
        generation: "abcdef0123456789abcdef0123456789",
        source_revision: "etag",
        dependencies: &dependencies,
        lineage: Some(&origin),
    };
    let value = serde_json::json!({"value":1});
    let flow = Flow::new(Classification::Restricted);
    let start = std::time::Instant::now();
    let token = ReceiptSigner::new(&[17; 32])?
        .with_pages(reopen()?)
        .batch()
        .prepare(&scope, &flow, &value)?
        .publish()?;
    let issue = start.elapsed();
    let reader = ReceiptSigner::new(&[17; 32])?.with_pages(reopen()?);
    let start = std::time::Instant::now();
    let recovered =
        reader.verify(&token, scope.tenant, scope.instance_id, &value)?;
    let replay = start.elapsed();
    assert!(recovered.dependencies == dependencies && recovered.flow == flow);
    assert!(
        reader
            .verify(&token, "tenant_b", scope.instance_id, &value)
            .is_err()
    );
    eprintln!(
        "disk obligations={} token={} issue={issue:?} replay={replay:?}",
        dependencies.len(),
        token.len()
    );
    Ok(())
}

/// Keeps private worker evidence out of generic graph and search projections.
pub(super) fn redact_worker_provenance(mut properties: Value) -> Value {
    if let Some(fields) = properties.as_object_mut() {
        fields.retain(|name, _| {
            !matches!(
                name.as_str(),
                "gol_receipt" |
                    "gol_state_receipt" |
                    "gol_instance_id" |
                    "gol_state_id" |
                    "gol_value" |
                    "gol_state_value"
            )
        });
    }
    properties
}

/// Only admitted properties reach GraphQL or an agent.
#[derive(Debug, Serialize)]
pub struct GolProperty {
    pub key: String,
    pub name: String,
    pub type_name: String,
}

/// The transport carries a projection, never another ontology definition.
#[derive(Debug, Serialize)]
pub struct GolSymbol {
    pub key: String,
    pub name: String,
    pub kind: String,
    pub references: Vec<String>,
    pub properties: Vec<GolProperty>,
}

#[derive(Debug, Serialize)]
pub struct GolSymbols {
    pub generation: String,
    pub symbols: Vec<GolSymbol>,
}

/// Compatibility and field selections are explicit at every schema request.
pub struct SchemaQuery {
    pub ontology_id: String,
    pub generation: Option<String>,
    pub target: String,
    pub profile: SchemaProfile,
    pub fields: Vec<String>,
}

/// Trusted deployment facts are not accepted from sources or API bodies.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RuntimeProfile {
    issuer: String,
    metadata_destination: QualifiedName,
    metadata_purpose: QualifiedName,
    source_destination: QualifiedName,
    source_purpose: QualifiedName,
    context_floor: Flow,
    shared_state_floor: Flow,
    ingress_floors: BTreeMap<String, Flow>,
    /// Exact service and target admitted for each tenant/group.
    #[serde(default)]
    related_resource_bindings: BTreeMap<String, RelatedResourceBinding>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RelatedResourceBinding {
    issuer: String,
    target: String,
}

struct Backend {
    compiler_revision: AuthorityRevision,
    authority: GolAuthorityConfig,
    profile: RuntimeProfile,
    client: aws_sdk_s3::Client,
    bucket: String,
    raw_bucket: String,
    worker_key: Option<ring::hmac::Key>,
    handoff_issuer_key: Option<ring::hmac::Key>,
    attachment_receiver_key: Option<ring::hmac::Key>,
    document_receiver_key: Option<ring::hmac::Key>,
    document_transfers: DocumentTransfers,
    signer: Option<receipts::ReceiptSigner>,
    provider: spicedb::SpiceDb,
    stores: RwLock<BTreeMap<String, BTreeMap<String, RemoteStore>>>,
}

/// Runtime reads contain no parser, import loading or source compilation.
pub struct GolService {
    registry: RegistryClient,
    identity: Arc<IdentityService>,
    iam: Arc<dyn IamStore>,
    auth: Arc<dyn Authorization>,
    backend: Option<Backend>,
    admissions: admission::AdmissionRegistry,
    workers: host::Workers,
    partition_readers: OnceLock<(Weak<SearchService>, Weak<InstanceService>)>,
    analytics_causal: OnceLock<Weak<super::causal::CausalService>>,
    native_settlements: Option<Arc<dyn NativeSettlements>>,
}

impl GolService {
    /// Loads only deployment-owned configuration; absent configuration closes
    /// GOL routes without falling back to the removed ontology implementation.
    pub async fn from_environment(
        registry: RegistryClient,
        identity: Arc<IdentityService>,
        iam: Arc<dyn IamStore>,
        auth: Arc<dyn Authorization>,
        s3: Option<&crate::config::S3Config>,
        spicedb_endpoint: &str,
        spicedb_token: &str,
    ) -> Result<Self> {
        let authority = std::env::var_os("GOL_AUTHORITY_CONFIG_PATH");
        let profile = std::env::var_os("GOL_RUNTIME_CONFIG_PATH");
        let bucket = std::env::var("GOL_ARTIFACT_BUCKET").ok();
        let backend = match (authority, profile, bucket) {
            (None, None, None) => None,
            (Some(authority), Some(profile), Some(bucket)) => {
                let authority: GolAuthorityConfig = read_config(
                    DeploymentFile::Authority,
                    Path::new(&authority),
                )?;
                let profile: RuntimeProfile =
                    read_config(DeploymentFile::Runtime, Path::new(&profile))?;
                ensure!(
                    !profile.issuer.is_empty() && !bucket.is_empty(),
                    "Incomplete GOL runtime configuration"
                );
                let storage =
                    s3.context("GOL storage configuration is required")?;
                let credentials = aws_sdk_s3::config::Credentials::new(
                    secrecy::ExposeSecret::expose_secret(&storage.access_key),
                    secrecy::ExposeSecret::expose_secret(&storage.secret_key),
                    None,
                    None,
                    "gol-runtime",
                );
                let shared = aws_config::defaults(
                    aws_config::BehaviorVersion::latest(),
                )
                .endpoint_url(&storage.endpoint)
                .region(aws_config::Region::new(storage.region.clone()))
                .credentials_provider(credentials)
                .load()
                .await;
                let client = aws_sdk_s3::Client::from_conf(
                    aws_sdk_s3::config::Builder::from(&shared)
                        .force_path_style(true)
                        .build(),
                );
                let provider = spicedb::SpiceDb::connect(
                    spicedb_endpoint,
                    spicedb_token,
                    &authority,
                )
                .await?;
                let worker_key = deployment_key(
                    "GOL_WORKER_KEY_PATH",
                    DeploymentFile::WorkerKey,
                )?;
                let signing_key = deployment_key(
                    "GOL_EFFECT_KEY_PATH",
                    DeploymentFile::EffectKey,
                )?;
                let handoff_issuer_key = handoff_issuer_key(
                    worker_key.as_deref(),
                    signing_key.as_deref(),
                )?;
                let attachment_receiver_key = scribe_attachment_receiver_key(
                    worker_key.as_deref(),
                    signing_key.as_deref(),
                    handoff_issuer_key.as_ref(),
                )?;
                let document_receiver_key = scribe_document_receiver_key(
                    worker_key.as_deref(),
                    signing_key.as_deref(),
                    handoff_issuer_key.as_ref(),
                    attachment_receiver_key.as_ref(),
                )?;
                Some(Backend {
                    compiler_revision: authority.compiler_revision()?,
                    authority,
                    profile,
                    client,
                    bucket,
                    raw_bucket: storage.bucket.clone(),
                    worker_key: worker_key.as_deref().map(to_channel_key),
                    handoff_issuer_key,
                    attachment_receiver_key,
                    document_receiver_key,
                    document_transfers: DocumentTransfers::new(),
                    signer: signing_key
                        .as_deref()
                        .map(|key| receipts::ReceiptSigner::new(key))
                        .transpose()?,
                    provider,
                    stores: RwLock::new(BTreeMap::new()),
                })
            },
            _ => anyhow::bail!(
                "GOL authority, runtime profile and artifact bucket must be configured together"
            ),
        };
        Ok(Self {
            registry,
            identity,
            iam,
            auth,
            backend,
            admissions: admission::AdmissionRegistry::new(
                1024,
                Duration::from_secs(900),
            )?,
            workers: host::Workers::new()?,
            partition_readers: OnceLock::new(),
            analytics_causal: OnceLock::new(),
            native_settlements: None,
        })
    }

    /// The composition root uses the validated GOL bucket for private
    /// instance archives. A disabled runtime has no publication worker.
    pub(crate) fn artifact_bucket(&self) -> Option<&str> {
        self.backend.as_ref().map(|backend| backend.bucket.as_str())
    }

    pub(crate) fn install_partition_readers(
        &self,
        search: &Arc<SearchService>,
        instances: &Arc<InstanceService>,
    ) -> Result<()> {
        self.partition_readers
            .set((Arc::downgrade(search), Arc::downgrade(instances)))
            .map_err(|_| anyhow::anyhow!("Duplicate partition readers"))
    }

    fn scope_search(&self) -> Result<Arc<SearchService>> {
        self.partition_readers
            .get()
            .and_then(|(search, _)| search.upgrade())
            .context("Search unavailable")
    }

    /// Keep a weak reference because causal release itself depends on GOL.
    pub(crate) fn bind_analytics_causal(
        &self,
        causal: &Arc<super::causal::CausalService>,
    ) -> Result<()> {
        self.analytics_causal
            .set(Arc::downgrade(causal))
            .map_err(|_| anyhow::anyhow!("Duplicate causal reader"))
    }

    fn scope_instances(&self) -> Result<Arc<InstanceService>> {
        self.partition_readers
            .get()
            .and_then(|(_, instances)| instances.upgrade())
            .context("Instances unavailable")
    }

    pub(crate) fn with_evidence_pages(
        mut self,
        pages: Option<Arc<dyn EvidencePages>>,
    ) -> Result<Self> {
        if let Some(pages) = pages {
            let backend =
                self.backend.as_mut().context("Evidence requires GOL")?;
            let signer = backend
                .signer
                .take()
                .context("Evidence requires a signer")?;
            backend.signer = Some(signer.with_pages(pages));
        }
        Ok(self)
    }

    pub(crate) fn with_native_settlements(
        mut self,
        store: Arc<dyn NativeSettlements>,
    ) -> Self {
        self.native_settlements = Some(store);
        self
    }

    /// Rechecks every metadata candidate even when its index pages are cached.
    pub async fn symbols(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        ontology: &str,
        generation: Option<&str>,
    ) -> Result<GolSymbols> {
        self.ontology_access(tenant, user, context, ontology)
            .await?;
        let backend = self.backend()?;
        let archive = backend.open(tenant, ontology, generation).await?;
        let actor = self.actor(tenant, user).await?;
        let state = Arc::new(
            galadril_ontology::authorization::ExecutionContext::from_inputs(
                &actor.principal(),
                actor.clearance.clone(),
                backend.profile.context_floor.clone(),
            )?,
        );
        let mut symbols = Vec::new();
        for candidate in &archive
            .provenance()
            .context("GOL provenance unavailable")?
            .candidates
        {
            let access =
                backend.metadata_access(tenant, candidate.clone().into())?;
            let prepared =
                snapshot::Snapshot::prepare(snapshot::SnapshotRequest {
                    archive: &archive,
                    access: &access,
                    actor: &actor,
                    state: Arc::clone(&state),
                    facts: context,
                    authority: &backend.authority,
                    context_flow: &backend.profile.context_floor,
                })
                .await;
            let Ok(prepared) = prepared else {
                continue;
            };
            let projection = prepared.projection(access, BTreeSet::new())?;
            if let Some(description) = archive
                .describe(&projection, &prepared, &backend.provider)
                .await
            {
                symbols.push(symbol(description)?);
            }
        }
        Ok(GolSymbols {
            generation: archive.generation().to_string(),
            symbols,
        })
    }

    /// Exports one generation without relaunching a compiler or loading
    /// sources.
    pub async fn schema(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        query: SchemaQuery,
    ) -> Result<Value> {
        ensure!(query.fields.len() <= 1024, "GOL projection unavailable");
        self.ontology_access(tenant, user, context, &query.ontology_id)
            .await?;
        let backend = self.backend()?;
        let archive = backend
            .open(tenant, &query.ontology_id, query.generation.as_deref())
            .await?;
        let target = resolve(&archive, &query.target)?;
        let access = backend.metadata_access(tenant, target)?;
        let actor = self.actor(tenant, user).await?;
        let state = Arc::new(
            galadril_ontology::authorization::ExecutionContext::from_inputs(
                &actor.principal(),
                actor.clearance.clone(),
                backend.profile.context_floor.clone(),
            )?,
        );
        let prepared =
            snapshot::Snapshot::prepare(snapshot::SnapshotRequest {
                archive: &archive,
                access: &access,
                actor: &actor,
                state,
                facts: context,
                authority: &backend.authority,
                context_flow: &backend.profile.context_floor,
            })
            .await?;
        let fields = query
            .fields
            .iter()
            .map(|name| name.parse())
            .collect::<Result<BTreeSet<Name>, _>>()?;
        let projection = prepared.projection(access, fields)?;
        let options = ExportOptions {
            profile: query.profile,
            integers: IntegerEncoding::DecimalStrings,
            ..ExportOptions::default()
        };
        let mappings = registered_json_mappings()?;
        let description = archive
            .describe(&projection, &prepared, &backend.provider)
            .await
            .context("GOL projection unavailable")?;
        let parts: &[SchemaPart] = if description.kind == SymbolKind::Action {
            &[SchemaPart::ActionInput, SchemaPart::ActionOutput]
        } else {
            &[SchemaPart::Value]
        };
        let mut documents = Vec::with_capacity(parts.len());
        for part in parts {
            let schema = archive
                .export_schema(
                    &ExportRequest {
                        projection: &projection,
                        part: *part,
                        options: &options,
                        mappings: &mappings,
                    },
                    &prepared,
                    &backend.provider,
                )
                .await?;
            documents.push(schema.schema().clone());
        }
        match documents.as_slice() {
            [value] => Ok(value.clone()),
            [input, output] => Ok(
                serde_json::json!({"inputSchema":input,"outputSchema":output}),
            ),
            _ => anyhow::bail!("GOL projection unavailable"),
        }
    }

    fn backend(&self) -> Result<&Backend> {
        self.backend.as_ref().context("GOL runtime unavailable")
    }

    async fn actor(
        &self,
        tenant: &str,
        user: &str,
    ) -> Result<admission::Actor> {
        self.identity.verify_user(tenant, user).await?;
        let backend = self.backend()?;
        let clearance = self
            .iam
            .gol_clearance(tenant, user)
            .await?
            .context("GOL clearance unavailable")?;
        Ok(admission::Actor {
            issuer: backend.profile.issuer.clone().into_boxed_str(),
            tenant: tenant.into(),
            subject_type: "user".into(),
            subject_id: user.into(),
            cedar: cedar_policy::EntityUid::from_type_name_and_id(
                backend.authority.cedar_principal.parse()?,
                cedar_policy::EntityId::new(user),
            ),
            clearance,
        })
    }

    async fn ontology_access(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        ontology: &str,
    ) -> Result<()> {
        let _: galadril_ontology::OntologyId = ontology.parse()?;
        self.identity.verify_user(tenant, user).await?;
        ensure!(
            self.auth
                .is_authorized(
                    user,
                    tenant,
                    Permission::View,
                    "ontology",
                    ontology,
                    Some(context)
                )
                .await?,
            "GOL unavailable"
        );
        Ok(())
    }
}

impl Backend {
    fn source_floor(&self, clearance: Clearance) -> Result<()> {
        let sink = self
            .authority
            .sinks
            .get(&self.profile.source_destination)
            .context("GOL source sink unavailable")?;
        ensure!(
            sink.kind == SinkKind::Internal &&
                sink.purposes.contains(&self.profile.source_purpose),
            "GOL source sink unavailable"
        );
        let mut destination = Flow::new(sink.clearance);
        destination.compartments = sink.compartments.clone();
        let computation = Computation::from_inputs(
            clearance,
            self.authority
                .authoring_floor
                .join(&self.profile.context_floor),
        )?;
        computation.check_write(
            &destination,
            &self.profile.source_destination,
            &self.profile.source_purpose,
        )?;
        Ok(())
    }

    async fn open(
        &self,
        tenant: &str,
        ontology: &str,
        generation: Option<&str>,
    ) -> Result<RemoteArchive> {
        let cached = self
            .stores
            .read()
            .map_err(|_| anyhow::anyhow!("GOL cache unavailable"))?
            .get(tenant)
            .and_then(|items| items.get(ontology))
            .cloned();
        let store = if let Some(store) = cached {
            store
        } else {
            let namespace =
                format!("t_{:x}", Sha256::digest(tenant.as_bytes()))
                    .parse()?;
            let store = RemoteStore::connect_namespace(
                self.client.clone(),
                &self.bucket,
                tenant,
                namespace,
                ontology.parse()?,
                RemoteOptions::default(),
            )
            .await?;
            let mut stores = self
                .stores
                .write()
                .map_err(|_| anyhow::anyhow!("GOL cache unavailable"))?;
            let count = stores.values().map(BTreeMap::len).sum::<usize>();
            if let Some(existing) =
                stores.get(tenant).and_then(|items| items.get(ontology))
            {
                existing.clone()
            } else {
                ensure!(count < 1024, "GOL runtime capacity reached");
                // Cap retained input bytes for static definitions at 48 MiB
                // across current pins. Other stores use verified cold reads.
                let store = if count < 64 {
                    store.with_definition_cache()
                } else {
                    store
                };
                stores
                    .entry(tenant.to_owned())
                    .or_default()
                    .insert(ontology.to_owned(), store.clone());
                store
            }
        };
        let archive = match generation {
            Some(id) => {
                store.open_generation(id.parse::<Generation>()?).await?
            },
            None => store.open().await?,
        };
        let versions = archive.versions();
        let provenance =
            archive.provenance().context("GOL provenance unavailable")?;
        ensure!(
            versions.contract == self.compiler_revision &&
                versions.relationship_schema ==
                    self.authority.relationship_schema &&
                versions.bridge == self.authority.bridge &&
                versions.cedar == self.authority.cedar_revision &&
                versions.ifc == galadril_ontology::Version::new(2, 0, 0) &&
                versions.ontologies == provenance.modules,
            "GOL authority changed"
        );
        Ok(archive)
    }

    fn metadata_access(
        &self,
        tenant: &str,
        target: Reference,
    ) -> Result<Access> {
        Ok(Access {
            instance: Instance {
                tenant: tenant.into(),
                owner: owner(&target)?.clone(),
                id: "__schema".into(),
            },
            route: Route::new(target, Operation::Describe),
            destination: self.profile.metadata_destination.clone(),
            purpose: self.profile.metadata_purpose.clone(),
        })
    }
}

#[async_trait::async_trait]
impl GolDisclosure for GolService {
    async fn admit_creation(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        _ontology: &str,
    ) -> Result<()> {
        let actor = self.actor(tenant, user).await?;
        ensure!(
            self.auth
                .is_authorized(
                    user,
                    tenant,
                    Permission::CreateOntology,
                    "tenant",
                    tenant,
                    Some(context)
                )
                .await?,
            "GOL source access denied"
        );
        self.backend()?.source_floor(actor.clearance)
    }

    async fn admit_catalog(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        summary: &GolSummary,
    ) -> Result<bool> {
        if self
            .admit_source(
                tenant,
                user,
                context,
                &summary.ontology_id,
                Some(&summary.source_revision),
            )
            .await
            .is_ok()
        {
            return Ok(true);
        }
        if summary.active_generation.is_none() {
            return Ok(false);
        }
        match self
            .symbols(
                tenant,
                user,
                context,
                &summary.ontology_id,
                summary.active_generation.as_deref(),
            )
            .await
        {
            Ok(result) => Ok(!result.symbols.is_empty()),
            Err(_) => Ok(false),
        }
    }

    async fn admit_source(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        ontology: &str,
        _revision: Option<&str>,
    ) -> Result<()> {
        let backend = self.backend()?;
        let actor = self.actor(tenant, user).await?;
        let exists = self
            .auth
            .is_authorized(
                user,
                tenant,
                Permission::Manage,
                "ontology",
                ontology,
                Some(context),
            )
            .await?;
        ensure!(exists, "GOL source access denied");
        backend.source_floor(actor.clearance)
    }
}

fn read_config<T: serde::de::DeserializeOwned>(
    kind: DeploymentFile,
    path: &Path,
) -> Result<T> {
    let bytes = kind
        .read(path)
        .context("GOL deployment configuration unavailable")?;
    serde_json::from_slice(&bytes)
        .context("Invalid GOL deployment configuration")
}

fn owner(reference: &Reference) -> Result<&SymbolRef> {
    match reference {
        Reference::Symbol(symbol) => Ok(symbol),
        Reference::Field(field) => Ok(&field.owner),
        _ => anyhow::bail!("GOL target unavailable"),
    }
}

fn resolve(archive: &RemoteArchive, key: &str) -> Result<Reference> {
    ensure!(key.len() <= 512, "GOL target unavailable");
    let provenance =
        archive.provenance().context("GOL provenance unavailable")?;
    for candidate in &provenance.candidates {
        let prefix = format!(
            "{}::{}",
            candidate.key().ontology(),
            candidate.key().name()
        );
        if key == prefix {
            return Ok(candidate.clone().into());
        }
        if let Some(field) = key
            .strip_prefix(&prefix)
            .and_then(|tail| tail.strip_prefix('.')) &&
            !field.contains('.')
        {
            return Ok(galadril_ontology::FieldRef::new(
                candidate.clone(),
                field.parse()?,
            )
            .into());
        }
    }
    anyhow::bail!("GOL target unavailable")
}

fn symbol(value: SymbolDescription) -> Result<GolSymbol> {
    let owner = owner(&value.target)?;
    let key = match &value.target {
        Reference::Field(field) => format!(
            "{}::{}.{}",
            owner.key().ontology(),
            owner.key().name(),
            field.name
        ),
        _ => format!("{}::{}", owner.key().ontology(), owner.key().name()),
    };
    let mut references = BTreeSet::new();
    let mut properties = Vec::with_capacity(value.properties.len());
    for property in value.properties {
        let ty = match property.kind {
            FieldKind::Key(ty) | FieldKind::Value(ty) => ty,
            FieldKind::OwnedAttribute { attribute, .. } => {
                TypeRef::Named(attribute)
            },
            _ => anyhow::bail!("GOL property unavailable"),
        };
        let type_name = type_name(&ty, &mut references)?;
        properties.push(GolProperty {
            key: format!("{key}.{}", property.name),
            name: property.name.to_string(),
            type_name,
        });
    }
    for role in value.roles {
        references.insert(format!(
            "{}::{}",
            role.role.entity.key().ontology(),
            role.role.entity.key().name()
        ));
    }
    Ok(GolSymbol {
        key,
        name: owner.key().name().to_string(),
        kind: kind(value.kind)?.to_owned(),
        references: references.into_iter().collect(),
        properties,
    })
}

fn kind(kind: SymbolKind) -> Result<&'static str> {
    Ok(match kind {
        SymbolKind::Entity => "entity",
        SymbolKind::Relation => "relation",
        SymbolKind::Attribute => "attribute",
        SymbolKind::TypeAlias => "type",
        SymbolKind::Struct => "struct",
        SymbolKind::Enum => "enum",
        SymbolKind::Invariant => "invariant",
        SymbolKind::Derive => "derive",
        SymbolKind::View => "view",
        SymbolKind::Action => "action",
        _ => anyhow::bail!("GOL category unavailable"),
    })
}

fn type_name(
    ty: &TypeRef,
    references: &mut BTreeSet<String>,
) -> Result<String> {
    Ok(match ty {
        TypeRef::Primitive(primitive) => format!("{primitive:?}"),
        TypeRef::Named(symbol) | TypeRef::Entity(symbol) => {
            let key = format!(
                "{}::{}",
                symbol.key().ontology(),
                symbol.key().name()
            );
            references.insert(key.clone());
            if matches!(ty, TypeRef::Entity(_)) {
                format!("Ref<{key}>")
            } else {
                key
            }
        },
        TypeRef::Option(inner) => {
            format!("Option<{}>", type_name(inner, references)?)
        },
        TypeRef::List { element, .. } => {
            format!("List<{}>", type_name(element, references)?)
        },
        TypeRef::External(id) => id.name().to_string(),
        _ => anyhow::bail!("GOL type unavailable"),
    })
}

/// Read only deployment-owned exact-size keys; missing keys disable worker
/// authority.
fn deployment_key(
    name: &str,
    kind: DeploymentFile,
) -> Result<Option<secrecy::zeroize::Zeroizing<[u8; 32]>>> {
    std::env::var_os(name)
        .map(|path| {
            kind.read_key(Path::new(&path))
                .map(secrecy::zeroize::Zeroizing::new)
        })
        .transpose()
        .context("GOL deployment credential unavailable")
}

fn to_channel_key(key: &[u8; 32]) -> ring::hmac::Key {
    ring::hmac::Key::new(ring::hmac::HMAC_SHA256, key)
}

/// The ingress-only key is absent from scientific worker mounts.
fn handoff_issuer_key(
    worker: Option<&[u8; 32]>,
    signer: Option<&[u8; 32]>,
) -> Result<Option<ring::hmac::Key>> {
    let Some(bytes) = optional_channel_key(
        "GOL_HANDOFF_AUTHORITY_KEY_PATH",
        Path::new("/run/gol-handoff-secrets/issuer-key"),
    )?
    else {
        return Ok(None);
    };

    ensure!(
        worker.is_some_and(|worker| worker != &*bytes) &&
            signer.is_some_and(|signer| signer != &*bytes),
        "GOL handoff issuer requires independent deployment authority"
    );

    Ok(Some(to_channel_key(&bytes)))
}

/// A key unique to the Scribe attachment receiver; absent means disabled.
fn scribe_attachment_receiver_key(
    worker: Option<&[u8; 32]>,
    signer: Option<&[u8; 32]>,
    issuer: Option<&ring::hmac::Key>,
) -> Result<Option<ring::hmac::Key>> {
    let Some(bytes) = optional_channel_key(
        "GOL_SCRIBE_ATTACHMENT_KEY_PATH",
        Path::new("/run/gol-scribe-attachment-secrets/receiver-key"),
    )?
    else {
        return Ok(None);
    };
    select_scribe_attachment_key(&bytes, worker, signer, issuer).map(Some)
}

fn select_scribe_attachment_key(
    bytes: &[u8; 32],
    worker: Option<&[u8; 32]>,
    signer: Option<&[u8; 32]>,
    issuer: Option<&ring::hmac::Key>,
) -> Result<ring::hmac::Key> {
    let key = to_channel_key(bytes);
    let challenge = b"galadril.gol.independent-channel.v1";
    let tag = ring::hmac::sign(&key, challenge);
    ensure!(
        worker.is_some_and(|worker| worker != bytes) &&
            signer.is_some_and(|signer| signer != bytes) &&
            issuer.is_none_or(|issuer| ring::hmac::verify(
                issuer,
                challenge,
                tag.as_ref()
            )
            .is_err()),
        "GOL Scribe attachment receiver requires independent deployment authority"
    );
    Ok(key)
}

/// The generic receiver is disabled without its own mounted credential.
fn scribe_document_receiver_key(
    worker: Option<&[u8; 32]>,
    signer: Option<&[u8; 32]>,
    issuer: Option<&ring::hmac::Key>,
    attachment: Option<&ring::hmac::Key>,
) -> Result<Option<ring::hmac::Key>> {
    let Some(bytes) = optional_channel_key(
        "GOL_SCRIBE_DOCUMENT_RECEIVER_KEY_PATH",
        Path::new("/run/gol-scribe-document-receiver-secrets/receiver-key"),
    )?
    else {
        return Ok(None);
    };
    select_scribe_document_receiver_key(
        &bytes, worker, signer, issuer, attachment,
    )
    .map(Some)
}

fn select_scribe_document_receiver_key(
    bytes: &[u8; 32],
    worker: Option<&[u8; 32]>,
    signer: Option<&[u8; 32]>,
    issuer: Option<&ring::hmac::Key>,
    attachment: Option<&ring::hmac::Key>,
) -> Result<ring::hmac::Key> {
    let key = select_scribe_attachment_key(bytes, worker, signer, issuer)?;
    let challenge = b"galadril.gol.independent-channel.v1";
    let tag = ring::hmac::sign(&key, challenge);
    ensure!(
        attachment.is_none_or(|existing| ring::hmac::verify(
            existing,
            challenge,
            tag.as_ref()
        )
        .is_err()),
        "GOL document receiver requires independent deployment authority"
    );
    Ok(key)
}

fn optional_channel_key(
    name: &str,
    approved: &Path,
) -> Result<Option<secrecy::zeroize::Zeroizing<[u8; 32]>>> {
    let Some(path) = std::env::var_os(name) else {
        return Ok(None);
    };
    ensure!(
        path == approved.as_os_str() &&
            metadata(approved).is_ok_and(|file| file.is_file()),
        "GOL channel credential unavailable"
    );
    let mut file =
        File::open(approved).context("GOL channel credential unavailable")?;
    let metadata = file
        .metadata()
        .context("GOL channel credential unavailable")?;
    ensure!(
        metadata.is_file() && metadata.len() == 32,
        "GOL channel credential unavailable"
    );
    let mut bytes = secrecy::zeroize::Zeroizing::new([0; 32]);
    file.read_exact(bytes.as_mut_slice())
        .context("GOL channel credential unavailable")?;
    let mut overflow = secrecy::zeroize::Zeroizing::new([0; 1]);
    ensure!(
        file.read(overflow.as_mut_slice())
            .context("GOL channel credential unavailable")? ==
            0,
        "GOL channel credential exceeds its byte budget"
    );
    Ok(Some(bytes))
}
