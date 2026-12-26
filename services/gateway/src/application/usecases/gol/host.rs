//! Retain trusted input and authorization provenance across worker requests.

mod business;
mod checkpoint;
mod decision;
mod delivery;
pub(super) mod document_delivery;
mod embedding;
mod native_authorization;
mod partition;
mod related_resource;
mod resource_resolver;
mod result_rows;
mod scope;
mod sources;

use std::collections::{BTreeMap, BTreeSet};
use std::future::Future;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use galadril_ontology::archive::InvariantContractError;
use galadril_ontology::archive::remote::{
    RemoteArchive, RemoteDescriptionError, RemoteError,
};
use galadril_ontology::authorization::{
    Access, Decision, Denial, ExecutionContext, Flow, Instance, Operation,
    Route,
};
use galadril_ontology::export::{
    ExportError, ExportOptions, ExportRequest, IntegerEncoding, SchemaPart,
};
use galadril_ontology::{Name, Reference};
use galadril_registry::proto::{GetGolBindingRequest, GolBinding};
use resource_resolver::ResourceResolverPin;
pub(crate) use scope::validate_scenario_replay;
use sha2::{Digest, Sha256};
use tokio::sync::Mutex as AsyncMutex;
use uuid::Uuid;

use super::admission::{Actor, Admission, VerifiedInput};
use super::effect_scope::Permits;
use super::receipts::{
    Dependency, LabelReceipt, LineageOrigin, ReadBudget, ReceiptScope,
    ReceiptSigner, detached_budget, within_budget,
};
use super::runtime::{
    BeginEffects, CompleteEffects, EffectAuthority, EffectRequest,
    EffectResponse, EffectSubject, RequestedEffect, ResumeRequest,
    ResumeResponse, RuntimeError, RuntimeLease, RuntimeRequest, RuntimeSymbol,
    worker_metadata_targets,
};
use super::spicedb::DecisionProvider;
use super::{GolService, owner, resolve, snapshot, symbol};
use crate::application::ports::gol_native_settlements::{
    NATIVE_PENDING_SECONDS, NativeSettlement,
};
use crate::application::ports::upload_journal::UploadJournal;
use crate::application::usecases::authorization::{Permission, QueryContext};

/// Shares an immutable generation pin and its reader with in-flight requests.
struct Lease {
    pipeline: String,
    revision: String,
    block: String,
    binding_pipeline: String,
    binding_block: String,
    resource_resolver: Option<ResourceResolverPin>,
    ontology: String,
    source_revision: String,
    archive: RemoteArchive,
    targets: BTreeSet<String>,
    execution_metadata_opened: AtomicBool,
}

impl Lease {
    fn matches_binding(&self, mut binding: GolBinding) -> bool {
        binding.symbols.sort_unstable();
        binding.symbols.dedup();
        binding.head_revision_id == self.revision &&
            binding.pipeline_id == self.binding_pipeline &&
            binding.block_id == self.binding_block &&
            binding.ontology_id == self.ontology &&
            binding.generation == self.archive.generation().to_string() &&
            binding.source_revision == self.source_revision &&
            binding.symbols.iter().eq(self.targets.iter()) &&
            ResourceResolverPin::matches(
                self.resource_resolver.as_ref(),
                &binding,
            )
    }
}

struct WorkerMetadata {
    symbol: RuntimeSymbol,
    schema: Option<serde_json::Value>,
    fields: BTreeSet<Name>,
}

struct DependencyAuthority<'a> {
    actor: &'a Actor,
    calculation: &'a Arc<ExecutionContext>,
    facts: &'a QueryContext,
}

struct EffectBatch<'a> {
    read_budget: ReadBudget,
    worker: &'a Worker,
    lease: &'a Lease,
    actor: &'a Actor,
    current: Arc<RemoteArchive>,
    archives: BTreeMap<String, Arc<RemoteArchive>>,
    rechecked: BTreeSet<Dependency>,
    source_override: Option<related_resource::AttachmentSource>,
}

enum CheckedArchive {
    Pinned,
    Active,
}

enum EffectHistory {
    Pristine,
    Ordinary,
    NativeRunning {
        context_id: String,
        transfer_target: String,
        authorization_hash: [u8; 32],
    },
}

struct Worker {
    ingress_route: Option<(String, String, String, String)>,
    admission: Arc<Admission>,
    // An effect permit owns the gate after the request returns.
    gate: Arc<AsyncMutex<()>>,
    // Permits can invalidate their worker even after registry eviction.
    invalid: Arc<AtomicBool>,
    effects: Mutex<EffectHistory>,
    facts: QueryContext,
    leases: Mutex<BTreeMap<String, Arc<Lease>>>,
    detached: bool,
    dependencies: Mutex<BTreeSet<Dependency>>,
    pins: Mutex<BTreeMap<String, String>>,
    source_marker: [u8; 32],
    resume: Option<ResumedScope>,
    sealed: Mutex<Option<SealedStage>>,
    expires: Instant,
}

impl Worker {
    /// An incomplete history cannot authorize later control-dependent effects.
    /// Invalidate this admission before releasing the unchanged history.
    fn retain_dependencies(
        &self,
        additions: BTreeSet<Dependency>,
    ) -> Result<std::sync::MutexGuard<'_, BTreeSet<Dependency>>> {
        let mut history = self
            .dependencies
            .lock()
            .map_err(|_| RuntimeError::Unavailable)?;
        ensure!(!self.invalid.load(Ordering::Acquire), RuntimeError::Denied);
        let budget = if self.detached {
            detached_budget
        } else {
            within_budget
        };
        if !budget(&history, &additions) {
            self.invalid.store(true, Ordering::Release);
            tracing::warn!(
                event.name = "gol.worker.provenance.capacity",
                count = history.union(&additions).count(),
            );
            return Err(RuntimeError::Denied.into());
        }
        history.extend(additions);
        Ok(history)
    }

    fn accepts_effect(&self, native_running: bool) -> Result<bool> {
        let history = self
            .effects
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effect history unavailable"))?;
        Ok(matches!(
            (&*history, native_running),
            (EffectHistory::Pristine, _) | (EffectHistory::Ordinary, false)
        ))
    }

    fn covers_native_pending_window(&self, now: Instant) -> bool {
        self.expires.saturating_duration_since(now) >=
            Duration::from_secs(u64::from(NATIVE_PENDING_SECONDS))
    }

    fn accepts_checkpoint(&self, context: &str, target: &str) -> Result<bool> {
        let history = self
            .effects
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effect history unavailable"))?;
        match &*history {
            EffectHistory::NativeRunning {
                context_id,
                transfer_target,
                ..
            } => Ok(context_id == context && transfer_target == target),
            _ => Ok(true),
        }
    }
}

struct SealedStage {
    result_hash: [u8; 32],
    transfer_target: String,
    checkpoint: String,
}

struct ResumeAuthority {
    actor: Actor,
    input: VerifiedInput,
    facts: QueryContext,
}

struct ResumedWorker {
    authority: ResumeAuthority,
    scope: ResumedScope,
    dependencies: BTreeSet<Dependency>,
    pins: BTreeMap<String, String>,
    source_marker: [u8; 32],
    sealed: Option<SealedStage>,
}

struct ResumedScope {
    key: [u8; 32],
    command_id: Uuid,
    proof_hash: [u8; 32],
    exact_handoff: bool,
    producer: Option<String>,
    pipeline: String,
    revision: String,
    block: String,
}

/// Selects the deployment floor for one verified tenant and upload group.
fn ingress_floor<'a>(
    floors: &'a BTreeMap<String, Flow>,
    tenant: &str,
    group: &str,
) -> Option<&'a Flow> {
    floors.get(&format!("{tenant}/{group}"))
}

/// Matches the private worker transport's IEEE-754 values and exact integers.
fn worker_json_options() -> ExportOptions {
    ExportOptions {
        integers: IntegerEncoding::DecimalStrings,
        allow_float_rounding: true,
        ..ExportOptions::default()
    }
}

/// Keeps authority outages distinguishable on the private worker transport.
fn worker_runtime_failure(error: &anyhow::Error) -> RuntimeError {
    if matches!(
        error.downcast_ref::<ExportError>(),
        Some(
            ExportError::AuthorizationUnavailable |
                ExportError::ArchiveUnavailable
        )
    ) || matches!(
        error.downcast_ref::<RuntimeError>(),
        Some(RuntimeError::Unavailable)
    ) || matches!(
        error.downcast_ref::<RemoteError>(),
        Some(
            RemoteError::Expired |
                RemoteError::Timeout |
                RemoteError::Unavailable
        )
    ) {
        RuntimeError::Unavailable
    } else {
        RuntimeError::Denied
    }
}

/// Retry only confirmed storage outages. A missing object, an explicit
/// refusal or an invalid request cannot establish source authority.
fn source_head_failure(
    error: &aws_sdk_s3::error::SdkError<
        aws_sdk_s3::operation::head_object::HeadObjectError,
    >,
) -> RuntimeError {
    use aws_sdk_s3::error::SdkError;

    match error {
        SdkError::TimeoutError(_) => RuntimeError::Unavailable,
        SdkError::DispatchFailure(cause)
            if cause.is_io() || cause.is_timeout() =>
        {
            RuntimeError::Unavailable
        },
        _ if error.raw_response().is_some_and(|response| {
            (500..600).contains(&response.status().as_u16())
        }) =>
        {
            RuntimeError::Unavailable
        },
        _ => RuntimeError::Denied,
    }
}

fn policy_failure(reason: Denial) -> RuntimeError {
    if reason == Denial::Unavailable {
        RuntimeError::Unavailable
    } else {
        RuntimeError::Denied
    }
}

/// A metadata retry repeats the live checks against the same generation.
async fn retry_worker_metadata<T, F>(mut read: impl FnMut() -> F) -> Result<T>
where
    F: Future<Output = Result<T>>,
{
    match read().await {
        Err(error)
            if worker_runtime_failure(&error) == RuntimeError::Unavailable =>
        {
            tracing::debug!(event.name = "gol.worker.metadata.retry", archive_error = ?error.downcast_ref::<RemoteError>(), export_error = ?error.downcast_ref::<ExportError>());
            read().await
        },
        result => result,
    }
}

pub(super) struct Workers {
    journal: Option<Arc<dyn UploadJournal>>,
    entries: Mutex<BTreeMap<String, Arc<Worker>>>,
    permits: Permits,
}

impl Workers {
    pub fn new() -> Result<Self> {
        Ok(Self {
            journal: None,
            entries: Mutex::new(BTreeMap::new()),
            permits: Permits::new(1024, Duration::from_secs(30))?,
        })
    }
}

/// Commits a compatible generation set together, keeping old pins on denial.
fn record_generation_pins(
    pins: &mut BTreeMap<String, String>,
    incoming: impl IntoIterator<Item = (String, String)>,
) -> Result<()> {
    let mut pending = BTreeMap::new();
    for (name, generation) in incoming {
        ensure!(
            pending
                .get(&name)
                .or_else(|| pins.get(&name))
                .is_none_or(|existing| existing == &generation),
            "GOL computation mixes generations"
        );
        pending.insert(name, generation);
    }

    pins.append(&mut pending);
    Ok(())
}

fn verify_resume_command(
    receipt: &LabelReceipt,
    block: &str,
    command_id: Uuid,
    exact: bool,
) -> Result<()> {
    if exact {
        ensure!(
            !command_id.is_nil() &&
                receipt
                    .lineage
                    .as_ref()
                    .is_some_and(|origin| origin.handoff.is_some()),
            "GOL exact handoff unavailable"
        );
    }

    receipt.verify_command(block, command_id)
}

/// Use the same deterministic identity for pre-dispatch and worker checks.
fn source_instance_id(
    digest: &sha2::digest::Output<Sha256>,
    symbol: &str,
    destination: &str,
    purpose: &str,
) -> Result<Box<str>> {
    let local = serde_json::to_vec(&(symbol, destination, purpose))?;
    Ok(format!("gol:{digest:x}:{:x}", Sha256::digest(local)).into_boxed_str())
}

impl GolService {
    /// Reauthorize the exact source transfer for every Intake delivery.
    /// Provision source-scoped relationships only after durable admission.
    pub(crate) async fn authorize_dispatch(
        &self,
        session: &crate::domain::upload::Session,
        facts: &QueryContext,
    ) -> Result<bool> {
        self.dispatch_access(session, facts, true).await
    }

    async fn dispatch_access(
        &self,
        session: &crate::domain::upload::Session,
        facts: &QueryContext,
        provision: bool,
    ) -> Result<bool> {
        use crate::domain::upload::State;
        let route = &session.route;
        ensure!(
            (matches!(session.state, State::Admitted | State::Publishing) ||
                (!provision && session.state == State::Published)) &&
                !route.attach_only &&
                !session.object_etag.is_empty() &&
                !facts.mfa_verified,
            "Inactive ingestion"
        );
        if !self
            .auth
            .is_authorized(
                &session.owner,
                &session.tenant,
                Permission::View,
                "raw",
                &session.object,
                Some(facts),
            )
            .await?
        {
            return Ok(false);
        }
        let backend = self.backend()?;
        let actor = self.actor(&session.tenant, &session.owner).await?;
        let floor = ingress_floor(
            &backend.profile.ingress_floors,
            &session.tenant,
            &session.group,
        )
        .context("Unapproved channel")?;
        let state = Arc::new(ExecutionContext::from_inputs(
            &actor.principal(),
            actor.clearance.clone(),
            floor.join(&backend.profile.context_floor),
        )?);
        let archive = backend
            .open(&session.tenant, &route.ontology_id, None)
            .await?;
        if archive.generation().to_string() != route.generation ||
            archive
                .provenance()
                .context("Missing GOL provenance")?
                .source_revision
                .as_ref() !=
                route.source_revision
        {
            return Ok(false);
        }
        let target = resolve(&archive, &route.symbol_key)?;
        let source = format!("raw:{}", session.object);
        let destination = "kafka";
        let purpose = "pipeline_dispatch";
        let access = Access {
            instance: Instance {
                tenant: actor.tenant.clone(),
                owner: owner(&target)?.clone(),
                id: source_instance_id(
                    &Sha256::digest(source.as_bytes()),
                    &route.symbol_key,
                    destination,
                    purpose,
                )?,
            },
            route: Route::new(target, Operation::Transfer),
            destination: destination.parse()?,
            purpose: purpose.parse()?,
        };
        let request = snapshot::SnapshotRequest {
            archive: &archive,
            access: &access,
            actor: &actor,
            state,
            facts,
            authority: &backend.authority,
            context_flow: &backend.profile.context_floor,
        };
        let evidence =
            snapshot::DataSnapshotEvidence::new(&session.object_etag, None)?;
        let prepared =
            snapshot::Snapshot::prepare_data(request, evidence).await?;
        if provision {
            backend
                .provider
                .ensure_source_instance(
                    &access.instance,
                    &source,
                    &actor.subject_id,
                    &route.ontology_id,
                )
                .await?;
        }
        match archive
            .authorize_checked(&access, &prepared, &backend.provider)
            .await?
        {
            Decision::Allow => Ok(true),
            Decision::Deny(
                Denial::Relationship |
                Denial::Conditional |
                Denial::Cedar |
                Denial::Flow,
            ) => Ok(false),
            _ => anyhow::bail!("GOL dispatch unavailable"),
        }
    }

    /// Only the authenticated dispatcher can mint an independent input domain.
    /// Deployment floors classify the channel; user clearance is merely a
    /// ceiling.
    pub async fn issue_ingress(
        &self,
        session: &crate::domain::upload::Session,
        facts: &QueryContext,
    ) -> Result<String> {
        use crate::domain::upload::State;
        let tenant = session.tenant.as_str();
        let user = session.owner.as_str();
        let group = session.group.as_str();
        let source_object_id = session.object.as_str();
        let backend = self.backend()?;
        let actor = self.actor(tenant, user).await?;
        let floor =
            ingress_floor(&backend.profile.ingress_floors, tenant, group)
                .context("GOL ingress channel is not approved")?;
        ensure!(
            source_object_id.starts_with(&format!("{tenant}/")),
            "GOL ingress scope unavailable"
        );
        // The metadata marker is opaque evidence, never a live execution
        // capability.
        if matches!(session.state, State::Verifying | State::Promoting) {
            ensure!(
                !session.staging_etag.is_empty(),
                "Missing staged revision"
            );
            ExecutionContext::from_inputs(
                &actor.principal(),
                actor.clearance,
                floor.join(&backend.profile.context_floor),
            )?;
            return Ok(uuid::Uuid::new_v4().simple().to_string());
        }
        ensure!(
            matches!(session.state, State::Admitted | State::Publishing) &&
                !session.route.attach_only &&
                !session.object_etag.is_empty(),
            "Inactive ingestion"
        );
        ensure!(
            !facts.mfa_verified && !session.delegation.is_empty(),
            "Invalid delivery"
        );
        backend
            .signer
            .as_ref()
            .context("Missing GOL delivery signer")?
            .ingress_locator(tenant, source_object_id, &session.delegation)
    }

    async fn admit_delivery(
        &self,
        session: &crate::domain::upload::Session,
        facts: &QueryContext,
    ) -> Result<String> {
        let tenant = session.tenant.as_str();
        let source_object_id = session.object.as_str();
        let backend = self.backend()?;
        let actor = self.actor(tenant, &session.owner).await?;
        let floor = ingress_floor(
            &backend.profile.ingress_floors,
            tenant,
            &session.group,
        )
        .context("GOL ingress channel unavailable")?;
        let revision = session.object_etag.as_str();
        let source_marker: [u8; 32] = session
            .admission_hash
            .as_slice()
            .try_into()
            .context("Missing upload marker")?;
        let source_object_id = format!("raw:{source_object_id}");
        let now = Instant::now();
        let mut entries = self
            .workers
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?;
        entries.retain(|_, value| checkpoint::worker_is_retained(value, now));
        for (token, worker) in entries.iter() {
            if worker.ingress_route.is_some() &&
                worker.source_marker == source_marker &&
                worker.admission.input.source_object_id.as_ref() ==
                    source_object_id &&
                worker.admission.input.revision.as_ref() == revision
            {
                ensure!(
                    !worker.invalid.load(Ordering::Acquire) &&
                        worker.expires > now &&
                        self.admissions
                            .resolve(token, tenant, &source_object_id, now)?
                            .is_some(),
                    "Unsettled delivery"
                );
                if worker.admission.actor.clearance == actor.clearance &&
                    worker.matches_background(facts)
                {
                    return Ok(token.clone());
                }
            }
        }
        ensure!(entries.len() < 1024, "GOL runtime capacity reached");
        let token = self.admissions.admit(
            actor,
            VerifiedInput {
                source_object_id: source_object_id.as_str().into(),
                revision: revision.into(),
                flow: floor.join(&backend.profile.context_floor),
            },
            now,
        )?;
        let admitted = self
            .admissions
            .resolve(&token, tenant, &source_object_id, now)?
            .context("GOL admission unavailable")?;
        let mut facts = facts.clone();
        // Interactive MFA is not a renewable background credential.
        facts.mfa_verified = false;
        entries.insert(
            token.clone(),
            Arc::new(Worker {
                detached: self
                    .backend
                    .as_ref()
                    .and_then(|backend| backend.signer.as_ref())
                    .is_some_and(ReceiptSigner::detached),
                admission: admitted,
                gate: Arc::new(AsyncMutex::new(())),
                invalid: Arc::new(AtomicBool::new(false)),
                effects: Mutex::new(EffectHistory::Pristine),
                facts,
                leases: Mutex::new(BTreeMap::new()),
                dependencies: Mutex::new(BTreeSet::from([Dependency {
                    ontology: String::new(),
                    target: String::new(),
                    instance_id: source_object_id,
                    revision: revision.to_owned(),
                    operation: Operation::Read,
                }])),
                pins: Mutex::new(BTreeMap::new()),
                source_marker,
                ingress_route: Some((
                    session.route.pipeline_id.clone(),
                    session.route.revision_id.clone(),
                    session.route.block_id.clone(),
                    session.route.symbol_key.clone(),
                )),
                resume: None,
                sealed: Mutex::new(None),
                expires: now
                    .checked_add(Duration::from_secs(900))
                    .context("GOL runtime unavailable")?,
            }),
        );
        Ok(token)
    }

    /// A dedicated deployment credential authenticates the private worker
    /// channel.
    pub(crate) fn verify_worker_key(&self, encoded: &str) -> bool {
        self.backend
            .as_ref()
            .and_then(|backend| backend.worker_key.as_ref())
            .is_some_and(|key| {
                verify_channel_key(key, encoded, b"galadril.gol.worker.v1")
            })
    }

    /// The isolated ingress producer alone can attest exact broker input.
    pub(crate) fn verify_handoff_issuer_key(&self, encoded: &str) -> bool {
        self.backend
            .as_ref()
            .and_then(|backend| backend.handoff_issuer_key.as_ref())
            .is_some_and(|key| {
                verify_channel_key(
                    key,
                    encoded,
                    b"galadril.gol.handoff-issuer.v1",
                )
            })
    }

    pub(crate) async fn runtime_open(
        &self,
        mut request: RuntimeRequest,
    ) -> Result<super::runtime::OpenOutcome, RuntimeError> {
        if request.tenant_id.len() > 128 ||
            request.pipeline_id.len() > 128 ||
            request.pipeline_revision_id.len() > 128 ||
            request.block_id.len() > 128 ||
            request.source_object_id.len() > 1024 ||
            request.metadata_target.as_ref().is_some_and(|target| {
                target.is_empty() || target.len() > 512
            }) ||
            request.admission.len() != 32
        {
            return Err(RuntimeError::Invalid);
        }
        use super::runtime::OpenOutcome;
        let delivery_admission = match self.restore_delivery(&request).await? {
            delivery::Resolution::Ordinary => None,
            delivery::Resolution::Retired => {
                return Ok(OpenOutcome::Retired {
                    delivery_retired: true,
                });
            },
            delivery::Resolution::Restored(local) => {
                request.admission.clone_from(&local);
                Some(local)
            },
        };
        let mut phase = "admission";
        self.open_worker(request, &mut phase)
            .await
            .map(|lease| OpenOutcome::Granted {
                lease: Box::new(lease),
                delivery_admission,
            })
            .map_err(|error| {
                let failure = worker_runtime_failure(&error);
                tracing::warn!(event.name = "gol.worker.open.denied", phase, reason = ?failure, archive_error = ?error.downcast_ref::<RemoteError>(), export_error = ?error.downcast_ref::<ExportError>());
                failure
            })
    }

    pub(crate) async fn runtime_resume(
        &self,
        request: ResumeRequest,
    ) -> Result<ResumeResponse, RuntimeError> {
        if request.input_digest.is_some() {
            return Err(RuntimeError::Invalid);
        }

        let mut phase = "lineage";
        self.resume_worker(request, &mut phase)
            .await
            .map(|admission| ResumeResponse { admission })
            .map_err(|_| {
                tracing::warn!(event.name = "gol.worker.resume.denied", phase);
                RuntimeError::Denied
            })
    }

    async fn resume_worker(
        &self,
        request: ResumeRequest,
        phase: &mut &'static str,
    ) -> Result<String> {
        let receipt = self.command_lineage(&request)?;
        let origin = receipt.lineage.context("GOL lineage unavailable")?;
        *phase = "principal_and_input";
        let authority = self
            .resume_authority(&request.tenant_id, &origin, &receipt.flow)
            .await?;

        *phase = "admission";
        let mut key = Sha256::new();
        key.update(request.command_id.as_bytes());
        let proof_hash: [u8; 32] =
            Sha256::digest(request.lineage.as_bytes()).into();
        key.update(proof_hash);
        key.update(request.block_id.as_bytes());
        let key = key.finalize().into();
        self.admit_resumed(ResumedWorker {
            authority,
            scope: ResumedScope {
                key,
                command_id: request.command_id,
                proof_hash,
                exact_handoff: origin.handoff.is_some(),
                producer: origin.producer_block,
                pipeline: request.pipeline_id,
                revision: request.pipeline_revision_id,
                block: request.block_id,
            },
            dependencies: receipt.dependencies,
            pins: origin.pins,
            source_marker: origin.source_marker,
            sealed: None,
        })
    }

    fn command_lineage(
        &self,
        request: &ResumeRequest,
    ) -> Result<LabelReceipt> {
        ensure!(
            !request.block_id.is_empty() && request.block_id.len() <= 128,
            "GOL lineage scope rejected"
        );
        let receipt = self
            .backend()?
            .signer
            .as_ref()
            .context("GOL provenance unavailable")?
            .verify_lineage(
                &request.lineage,
                &request.tenant_id,
                &request.source_object_id,
                &request.pipeline_id,
                &request.pipeline_revision_id,
            )?;
        verify_resume_command(
            &receipt,
            &request.block_id,
            request.command_id,
            request.require_exact_handoff,
        )?;

        Ok(receipt)
    }

    async fn resume_authority(
        &self,
        tenant: &str,
        origin: &LineageOrigin,
        flow: &Flow,
    ) -> Result<ResumeAuthority> {
        let actor = self.actor(tenant, &origin.subject_id).await?;
        ensure!(actor.issuer.as_ref() == origin.issuer, "GOL issuer changed");
        let input = VerifiedInput {
            source_object_id: origin.source_object_id.as_str().into(),
            revision: origin.source_revision.as_str().into(),
            flow: flow.join(&self.backend()?.profile.context_floor),
        };
        let (session, facts) = self
            .verify_worker_source(&actor, &input, &origin.source_marker)
            .await?;
        ensure!(
            session.route.pipeline_id == origin.pipeline_id &&
                session.route.revision_id == origin.pipeline_revision_id &&
                self.current_delivery(&session, &facts).await?,
            RuntimeError::Denied
        );
        self.verify_actor_execute(&actor, &facts, &origin.pipeline_id)
            .await?;

        Ok(ResumeAuthority {
            actor,
            input,
            facts,
        })
    }

    fn admit_resumed(&self, pending: ResumedWorker) -> Result<String> {
        let now = Instant::now();
        self.workers.permits.reap(now)?;
        let mut entries = self
            .workers
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?;
        entries
            .retain(|_, worker| checkpoint::worker_is_retained(worker, now));
        if let Some(token) =
            checkpoint::current_admission(&mut entries, &pending, now)?
        {
            return Ok(token);
        }
        ensure!(entries.len() < 1024, "GOL runtime capacity reached");

        let ResumeAuthority {
            actor,
            input,
            facts,
        } = pending.authority;
        let tenant = actor.tenant.clone();
        let source = input.source_object_id.clone();
        let token = self.admissions.admit(actor, input, now)?;
        let admission = self
            .admissions
            .resolve(&token, &tenant, &source, now)?
            .context("GOL admission unavailable")?;
        let expires = now
            .checked_add(Duration::from_secs(900))
            .context("GOL runtime unavailable")?;
        entries.insert(
            token.clone(),
            Arc::new(Worker {
                detached: self
                    .backend
                    .as_ref()
                    .and_then(|backend| backend.signer.as_ref())
                    .is_some_and(ReceiptSigner::detached),
                ingress_route: None,
                admission,
                gate: Arc::new(AsyncMutex::new(())),
                invalid: Arc::new(AtomicBool::new(false)),
                effects: Mutex::new(EffectHistory::Pristine),
                facts,
                leases: Mutex::new(BTreeMap::new()),
                dependencies: Mutex::new(pending.dependencies),
                pins: Mutex::new(pending.pins),
                source_marker: pending.source_marker,
                resume: Some(pending.scope),
                sealed: Mutex::new(pending.sealed),
                expires,
            }),
        );
        tracing::debug!(event.name = "gol.worker.resume.admitted");

        Ok(token)
    }

    async fn open_worker(
        &self,
        request: RuntimeRequest,
        phase: &mut &'static str,
    ) -> Result<RuntimeLease> {
        let worker = self.worker(
            &request.admission,
            &request.tenant_id,
            &request.source_object_id,
        )?;
        if let Some((pipeline, revision, block, target)) =
            &worker.ingress_route
        {
            ensure!(
                pipeline == &request.pipeline_id &&
                    revision == &request.pipeline_revision_id &&
                    block == &request.block_id &&
                    request.metadata_target.as_ref() == Some(target),
                "Upload deployment changed"
            );
        }
        if let Some(scope) = &worker.resume {
            ensure!(
                scope.pipeline == request.pipeline_id &&
                    scope.revision == request.pipeline_revision_id &&
                    scope.block == request.block_id,
                "GOL lineage scope rejected"
            );
        }
        *phase = "boundary";
        let _boundary = self.worker_boundary(&worker).await?;
        ensure!(
            worker
                .sealed
                .lock()
                .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?
                .as_ref()
                .map_or_else(
                    || worker.accepts_effect(false),
                    |sealed| Ok(request.metadata_target.as_deref() ==
                        Some(&sealed.transfer_target)),
                )?,
            "GOL sealed stage only opens its transfer projection"
        );

        *phase = "principal_and_input";
        self.verify_worker(&worker, &request.pipeline_id).await?;
        *phase = "binding";
        let binding = self
            .registry
            .clone()
            .get_gol_binding(GetGolBindingRequest {
                tenant_id: request.tenant_id.clone(),
                pipeline_id: request.pipeline_id.clone(),
                pipeline_revision_id: request.pipeline_revision_id.clone(),
                block_id: request.block_id.clone(),
            })
            .await
            .context("GOL binding unavailable")?
            .into_inner();
        ensure!(
            binding.head_revision_id == request.pipeline_revision_id,
            "GOL binding scope changed"
        );
        if binding.pipeline_id != request.pipeline_id {
            self.verify_pipeline_execute(&worker, &binding.pipeline_id)
                .await?;
        }
        let existing = {
            worker
                .leases
                .lock()
                .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?
                .iter()
                .find(|(_, lease)| {
                    lease.pipeline == request.pipeline_id &&
                        lease.revision == request.pipeline_revision_id &&
                        lease.block == request.block_id
                })
                .map(|(id, lease)| (id.clone(), Arc::clone(lease)))
        };
        *phase = "lease";
        let (context_id, lease) = if let Some((id, lease)) = existing {
            ensure!(lease.matches_binding(binding), "GOL binding changed");
            (id, lease)
        } else {
            let resource_resolver =
                ResourceResolverPin::capture(&request, &binding)?;
            let archive = self
                .backend()?
                .open(
                    &request.tenant_id,
                    &binding.ontology_id,
                    Some(&binding.generation),
                )
                .await?;
            let provenance =
                archive.provenance().context("GOL provenance unavailable")?;
            ensure!(
                provenance.source_revision.as_ref() == binding.source_revision,
                "GOL source binding changed"
            );
            let targets = binding.symbols.into_iter().collect::<BTreeSet<_>>();
            ensure!(
                !targets.is_empty() && targets.len() <= 1024,
                "GOL binding selection unavailable"
            );

            let id = Uuid::new_v4().simple().to_string();
            let mut leases = worker
                .leases
                .lock()
                .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?;
            ensure!(leases.len() < 256, "GOL runtime capacity reached");
            ensure!(!leases.contains_key(&id), "GOL runtime unavailable");
            let mut pins = worker
                .pins
                .lock()
                .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?;
            record_generation_pins(
                &mut pins,
                std::iter::once((
                    binding.ontology_id.clone(),
                    binding.generation,
                ))
                .chain(provenance.dependencies.iter().map(
                    |(name, generation)| {
                        (name.to_string(), generation.to_string())
                    },
                )),
            )?;
            let lease = Arc::new(Lease {
                pipeline: request.pipeline_id,
                revision: request.pipeline_revision_id,
                block: request.block_id,
                binding_pipeline: binding.pipeline_id,
                binding_block: binding.block_id,
                resource_resolver,
                ontology: binding.ontology_id,
                source_revision: binding.source_revision,
                targets,
                archive,
                execution_metadata_opened: AtomicBool::new(false),
            });
            leases.insert(id.clone(), Arc::clone(&lease));
            (id, lease)
        };
        *phase = "dependencies";
        self.recheck_dependencies(&worker, &mut BTreeMap::new(), None)
            .await?;
        *phase = "metadata";
        let backend = self.backend()?;
        ensure!(backend.signer.is_some(), "GOL effect signing unavailable");
        let actor = self
            .actor(&request.tenant_id, &worker.admission.actor.subject_id)
            .await?;
        let mut symbols = Vec::new();
        let mut schemas = BTreeMap::new();
        let mut reader_lease = Arc::clone(&lease);
        for key in worker_metadata_targets(
            &lease.targets,
            request.metadata_target.as_deref(),
        )? {
            let (refreshed, metadata) = retry_worker_metadata(|| {
                let worker = worker.as_ref();
                let context_id = context_id.as_str();
                let actor = &actor;
                let reader = Arc::clone(&reader_lease);
                async move {
                    let reader =
                        self.refresh_lease(worker, context_id, reader).await?;
                    let metadata = self
                        .worker_metadata(worker, actor, &reader.archive, key)
                        .await?;
                    Ok((reader, metadata))
                }
            })
            .await?;
            reader_lease = refreshed;
            let Some(metadata) = metadata else {
                if request.metadata_target.is_some() {
                    return Err(RuntimeError::Denied.into());
                }
                continue;
            };
            if let Some(schema) = metadata.schema {
                schemas.insert(key.clone(), schema);
            }
            let mut additions = BTreeSet::new();
            additions.insert(Dependency {
                ontology: lease.ontology.clone(),
                target: key.clone(),
                instance_id: "__schema".into(),
                revision: lease.source_revision.clone(),
                operation: Operation::Describe,
            });
            for field in metadata.fields {
                additions.insert(Dependency {
                    ontology: lease.ontology.clone(),
                    target: format!("{key}.{field}"),
                    instance_id: "__schema".into(),
                    revision: lease.source_revision.clone(),
                    operation: Operation::Describe,
                });
            }
            drop(worker.retain_dependencies(additions)?);
            symbols.push(metadata.symbol);
        }
        let version = lease
            .archive
            .versions()
            .ontologies
            .iter()
            .find(|module| module.ontology().to_string() == lease.ontology)
            .context("GOL module unavailable")?
            .version()
            .to_string();
        if request.metadata_target.is_none() {
            reader_lease
                .execution_metadata_opened
                .store(true, Ordering::Release);
        }
        // Resumed attempts receive a new admission token. Only a verified
        // origin, principal, flow and deployment may share pure estimates.
        let scope = serde_json::to_vec(&(
            "gol.compute.v1",
            worker.source_marker,
            &worker.admission.input.revision,
            &actor.tenant,
            &actor.issuer,
            &actor.subject_type,
            &actor.subject_id,
            &actor.clearance.classification,
            &actor.clearance.compartments,
            worker.admission.context.current_label()?,
            &lease.pipeline,
            &lease.revision,
            &lease.block,
        ))?;
        Ok(RuntimeLease {
            computation_scope: format!("{:x}", Sha256::digest(scope)),
            tenant_id: request.tenant_id,
            ontology_id: lease.ontology.clone(),
            ontology_version: version,
            source_revision: lease.source_revision.clone(),
            generation_id: lease.archive.generation().to_string(),
            context_id,
            symbols,
            schemas,
        })
    }

    async fn worker_metadata(
        &self,
        worker: &Worker,
        actor: &Actor,
        archive: &RemoteArchive,
        key: &str,
    ) -> Result<Option<WorkerMetadata>> {
        let backend = self.backend()?;
        let target = resolve(archive, key)?;
        let access = backend.metadata_access(&actor.tenant, target)?;
        let prepared =
            snapshot::Snapshot::prepare(snapshot::SnapshotRequest {
                archive,
                access: &access,
                actor,
                state: Arc::clone(&worker.admission.context),
                facts: &worker.current_facts(),
                authority: &backend.authority,
                context_flow: &backend.profile.context_floor,
            })
            .await?;
        let projection = prepared.projection(access, BTreeSet::new())?;
        let description = match archive
            .describe_checked(&projection, &prepared, &backend.provider)
            .await
        {
            Ok(description) => description,
            Err(RemoteDescriptionError::Archive(error)) => {
                return Err(error.into());
            },
            Err(RemoteDescriptionError::Projection(
                ExportError::DescriptionDenied(reason),
            )) => {
                tracing::warn!(event.name = "gol.worker.metadata.withheld", reason = ?reason);
                return Ok(None);
            },
            Err(RemoteDescriptionError::Projection(
                ExportError::Unavailable,
            )) => {
                tracing::warn!(
                    event.name = "gol.worker.metadata.withheld",
                    reason = "projection_unavailable"
                );
                return Ok(None);
            },
            Err(RemoteDescriptionError::Projection(error)) => {
                return Err(error.into());
            },
        };
        let fields: BTreeSet<_> = description
            .properties
            .iter()
            .map(|property| property.name.clone())
            .collect();
        let roles = description
            .roles
            .iter()
            .map(|role| {
                (
                    role.name.to_string(),
                    galadril_registry::gol_service::symbol_key(
                        &role.role.entity,
                    ),
                )
            })
            .collect();
        let target = &projection.root.access.route.target;
        let version = owner(target)?.version().to_string();
        let mut described = symbol(description)?;
        let properties = described
            .properties
            .into_iter()
            .map(|property| {
                (
                    property.name,
                    serde_json::json!({"type": property.type_name}),
                )
            })
            .collect();
        if matches!(target, Reference::Field(_)) {
            described.kind = "field".into();
        }
        let projection =
            prepared.projection(projection.root.access, fields)?;
        let options = worker_json_options();
        let mappings = galadril_registry::gol::registered_json_mappings()?;
        let schema = archive
            .export_schema(
                &ExportRequest {
                    projection: &projection,
                    part: SchemaPart::Value,
                    options: &options,
                    mappings: &mappings,
                },
                &prepared,
                &backend.provider,
            )
            .await;
        ensure!(archive.is_live(), RemoteError::Expired);
        let schema = match schema {
            Ok(document) => Some(document.schema().clone()),
            Err(
                error @ (ExportError::AuthorizationUnavailable |
                ExportError::ArchiveUnavailable),
            ) => return Err(error.into()),
            Err(_) => None,
        };
        Ok(Some(WorkerMetadata {
            symbol: RuntimeSymbol {
                key: described.key,
                name: described.name,
                kind: described.kind,
                version,
                references: described.references,
                properties,
                roles,
            },
            schema,
            fields: projection.root.fields,
        }))
    }

    /// Refreshes expired physical readers without resetting calculation state.
    /// Exact-generation open rejects retired artifacts, preserving retention.
    async fn refresh_lease(
        &self,
        worker: &Worker,
        context_id: &str,
        lease: Arc<Lease>,
    ) -> Result<Arc<Lease>> {
        if lease.archive.is_live() {
            return Ok(lease);
        }
        let generation = lease.archive.generation().to_string();
        let archive = self
            .backend()?
            .open(
                &worker.admission.actor.tenant,
                &lease.ontology,
                Some(&generation),
            )
            .await?;
        ensure!(
            archive.provenance() == lease.archive.provenance(),
            "GOL source binding changed"
        );
        let refreshed = Arc::new(Lease {
            pipeline: lease.pipeline.clone(),
            revision: lease.revision.clone(),
            block: lease.block.clone(),
            binding_pipeline: lease.binding_pipeline.clone(),
            binding_block: lease.binding_block.clone(),
            resource_resolver: lease.resource_resolver.clone(),
            ontology: lease.ontology.clone(),
            source_revision: lease.source_revision.clone(),
            archive,
            targets: lease.targets.clone(),
            execution_metadata_opened: AtomicBool::new(
                lease.execution_metadata_opened.load(Ordering::Acquire),
            ),
        });
        worker
            .leases
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?
            .insert(context_id.to_owned(), Arc::clone(&refreshed));
        tracing::debug!(event.name = "gol.worker.reader.refreshed");
        Ok(refreshed)
    }

    fn worker(
        &self,
        token: &str,
        tenant: &str,
        source: &str,
    ) -> Result<Arc<Worker>> {
        self.workers.permits.reap(Instant::now())?;
        let admitted = self
            .admissions
            .resolve(token, tenant, source, Instant::now())?
            .context("GOL admission unavailable")?;
        let worker = self
            .workers
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?
            .get(token)
            .cloned()
            .context("GOL admission unavailable")?;
        if worker.invalid.load(Ordering::Acquire) {
            tracing::warn!(
                event.name = "gol.worker.invalid",
                reason = "incomplete_effect"
            );
        }
        ensure!(
            Arc::ptr_eq(&admitted, &worker.admission) &&
                !worker.invalid.load(Ordering::Acquire) &&
                Instant::now() < worker.expires,
            "GOL admission unavailable"
        );
        Ok(worker)
    }

    async fn verify_worker(
        &self,
        worker: &Worker,
        pipeline: &str,
    ) -> Result<()> {
        ensure!(
            !worker.invalid.load(Ordering::Acquire) &&
                Instant::now() < worker.expires,
            "GOL admission unavailable"
        );
        let (session, facts) = self
            .verify_worker_source(
                &worker.admission.actor,
                &worker.admission.input,
                &worker.source_marker,
            )
            .await?;
        ensure!(
            worker.matches_background(&facts) &&
                session.route.pipeline_id == pipeline &&
                !session.route.attach_only,
            RuntimeError::Denied
        );
        self.verify_actor_execute(&worker.admission.actor, &facts, pipeline)
            .await
    }

    async fn verify_worker_source(
        &self,
        actor: &Actor,
        input: &VerifiedInput,
        source_marker: &[u8; 32],
    ) -> Result<(crate::domain::upload::Session, QueryContext)> {
        let tenant = actor.tenant.as_ref();
        let user = actor.subject_id.as_ref();
        self.identity.verify_user(tenant, user).await?;
        let source = input
            .source_object_id
            .strip_prefix("raw:")
            .context("GOL input unavailable")?;
        let backend = self.backend()?;
        let head = backend
            .client
            .head_object()
            .bucket(&backend.raw_bucket)
            .key(source)
            .checksum_mode(aws_sdk_s3::types::ChecksumMode::Enabled)
            .send()
            .await
            .map_err(|error| source_head_failure(&error))?;
        let metadata = head.metadata().context("GOL input unavailable")?;
        let (session, facts) = self
            .verify_journal_source(tenant, source, &input.revision, metadata)
            .await?;
        ensure!(
            head.e_tag() == Some(input.revision.as_ref()) &&
                metadata.get("ingestion-sha256") ==
                    Some(&crate::domain::upload::checksum_hex(
                        head.checksum_sha256().context("Missing SHA-256")?
                    )?) &&
                metadata.get("tenant").map(String::as_str) == Some(tenant) &&
                metadata.get("owner").map(String::as_str) == Some(user) &&
                metadata.get("authz-origin").map(String::as_str) ==
                    Some("gateway") &&
                metadata.get("authz-gol-admission").is_some_and(|marker| {
                    let digest: [u8; 32] =
                        Sha256::digest(marker.as_bytes()).into();
                    &digest == source_marker
                }),
            "GOL input changed"
        );
        ensure!(
            self.auth
                .is_authorized(
                    user,
                    tenant,
                    Permission::View,
                    "raw",
                    source,
                    Some(&facts)
                )
                .await?,
            "GOL input unavailable"
        );
        Ok((session, facts))
    }

    async fn verify_pipeline_execute(
        &self,
        worker: &Worker,
        pipeline: &str,
    ) -> Result<()> {
        self.verify_actor_execute(
            &worker.admission.actor,
            &worker.current_facts(),
            pipeline,
        )
        .await
    }

    async fn verify_actor_execute(
        &self,
        actor: &Actor,
        facts: &QueryContext,
        pipeline: &str,
    ) -> Result<()> {
        ensure!(
            self.auth
                .is_authorized(
                    &actor.subject_id,
                    &actor.tenant,
                    Permission::Execute,
                    "pipeline",
                    pipeline,
                    Some(facts)
                )
                .await?,
            "GOL pipeline unavailable"
        );
        Ok(())
    }

    async fn recheck_dependencies(
        &self,
        worker: &Worker,
        archives: &mut BTreeMap<String, Arc<RemoteArchive>>,
        snapshot: Option<&DecisionProvider<'_>>,
    ) -> Result<BTreeSet<Dependency>> {
        let dependencies = worker
            .dependencies
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?
            .clone();
        let actor = self
            .actor(
                &worker.admission.actor.tenant,
                &worker.admission.actor.subject_id,
            )
            .await?;
        let added = self
            .recheck_dependency_set(
                DependencyAuthority {
                    actor: &actor,
                    calculation: &worker.admission.context,
                    facts: &worker.current_facts(),
                },
                &dependencies,
                archives,
                snapshot,
            )
            .await?;

        if added.is_empty() {
            Ok(dependencies)
        } else {
            Ok(worker.retain_dependencies(added)?.clone())
        }
    }

    async fn recheck_dependency_set(
        &self,
        context: DependencyAuthority<'_>,
        dependencies: &BTreeSet<Dependency>,
        archives: &mut BTreeMap<String, Arc<RemoteArchive>>,
        snapshot: Option<&DecisionProvider<'_>>,
    ) -> Result<BTreeSet<Dependency>> {
        let local;
        let relationships = if let Some(snapshot) = snapshot {
            snapshot
        } else {
            let authority = &self.backend()?.provider;
            local =
                if dependencies.iter().any(|entry| !entry.ontology.is_empty())
                {
                    authority
                        .read_snapshot(&context.actor.subject_id)
                        .await
                        .ok_or(RuntimeError::Unavailable)?
                } else {
                    authority.live()
                };
            &local
        };
        let mut added = ReadSet::default();
        for dependency in dependencies {
            let reads = self
                .recheck_dependency(
                    context.actor,
                    context.calculation,
                    context.facts,
                    dependency,
                    archives,
                    relationships,
                )
                .await?;
            added.add(
                reads
                    .into_iter()
                    .filter(|read| !dependencies.contains(read)),
            )?;
        }
        Ok(added.reads)
    }

    /// Releases the selected fields only while the result and all its inputs
    /// are visible to the requesting principal.
    pub(in crate::application::usecases) async fn verify_record_release(
        &self,
        (tenant, user): (&str, &str),
        facts: &QueryContext,
        (instance, key, encoded): (&str, &str, &str),
        value: &serde_json::Value,
        fields: &[&str],
    ) -> Result<()> {
        self.release_record(
            (tenant, user),
            facts,
            (instance, key, encoded),
            value,
            fields,
        )
        .await
        .map(drop)
    }

    async fn release_record(
        &self,
        (tenant, user): (&str, &str),
        facts: &QueryContext,
        (instance, key, encoded): (&str, &str, &str),
        value: &serde_json::Value,
        fields: &[&str],
    ) -> Result<Option<LineageOrigin>> {
        let backend = self.backend()?;
        let receipt = backend
            .signer
            .as_ref()
            .context("GOL provenance unavailable")?
            .verify(encoded, tenant, instance, value)?;
        let Reference::Symbol(symbol) = &receipt.target else {
            anyhow::bail!("GOL release requires a record");
        };
        ensure!(
            reference_key(&receipt.target) == key,
            "GOL release target mismatch"
        );
        let (module, _) = key
            .split_once("::")
            .context("GOL release target unavailable")?;
        let ontology = backend
            .authority
            .module_owners
            .get(&module.parse()?)
            .map_or_else(|| module.to_owned(), ToString::to_string);
        let actor = self.actor(tenant, user).await?;
        let state = Arc::new(ExecutionContext::from_inputs(
            &actor.principal(),
            actor.clearance.clone(),
            receipt.flow.join(&backend.profile.context_floor),
        )?);
        let mut archives = BTreeMap::new();
        let relationships = backend
            .provider
            .read_snapshot(&actor.subject_id)
            .await
            .ok_or(RuntimeError::Unavailable)?;
        for dependency in &receipt.dependencies {
            self.recheck_dependency(
                &actor,
                &state,
                facts,
                dependency,
                &mut archives,
                &relationships,
            )
            .await?;
        }
        let mut dependency = Dependency {
            ontology,
            target: key.to_owned(),
            instance_id: receipt.instance_id,
            revision: receipt.source_revision,
            operation: Operation::Read,
        };
        self.recheck_dependency(
            &actor,
            &state,
            facts,
            &dependency,
            &mut archives,
            &relationships,
        )
        .await?;
        for field in fields {
            ensure!(
                value.get(field).is_some(),
                "GOL release field unavailable"
            );
            dependency.target = reference_key(
                &galadril_ontology::FieldRef::new(
                    symbol.clone(),
                    field.parse()?,
                )
                .into(),
            );
            self.recheck_dependency(
                &actor,
                &state,
                facts,
                &dependency,
                &mut archives,
                &relationships,
            )
            .await?;
        }
        Ok(receipt.lineage)
    }

    async fn recheck_dependency(
        &self,
        actor: &Actor,
        state: &Arc<ExecutionContext>,
        facts: &QueryContext,
        dependency: &Dependency,
        archives: &mut BTreeMap<String, Arc<RemoteArchive>>,
        relationships: &DecisionProvider<'_>,
    ) -> Result<BTreeSet<Dependency>> {
        let backend = self.backend()?;
        if dependency.ontology.is_empty() &&
            dependency.target.starts_with("stored:")
        {
            self.recheck_stored(actor, facts, dependency).await?;
            return Ok(BTreeSet::new());
        }
        if dependency.ontology.is_empty() && dependency.target.is_empty() {
            let key = dependency
                .instance_id
                .strip_prefix("raw:")
                .context("GOL source provenance unavailable")?;
            ensure!(
                key.starts_with(&format!("{}/", actor.tenant)),
                "GOL source provenance unavailable"
            );
            let head = backend
                .client
                .head_object()
                .bucket(&backend.raw_bucket)
                .key(key)
                .checksum_mode(aws_sdk_s3::types::ChecksumMode::Enabled)
                .send()
                .await
                .map_err(|error| source_head_failure(&error))?;
            let metadata = head.metadata().context(RuntimeError::Denied)?;
            self.verify_journal_source(
                &actor.tenant,
                key,
                &dependency.revision,
                metadata,
            )
            .await?;
            ensure!(
                metadata.get("ingestion-sha256") ==
                    Some(&crate::domain::upload::checksum_hex(
                        head.checksum_sha256()
                            .context(RuntimeError::Denied)?
                    )?),
                RuntimeError::Denied
            );
            if head.e_tag() != Some(dependency.revision.as_str()) ||
                !self
                    .auth
                    .is_authorized(
                        &actor.subject_id,
                        &actor.tenant,
                        Permission::View,
                        "raw",
                        key,
                        Some(facts),
                    )
                    .await?
            {
                return Err(RuntimeError::Denied.into());
            }
            return Ok(BTreeSet::new());
        }
        // All dependency checks in this request share a bounded active
        // archive. SpiceDB and Cedar still decide every concrete obligation.
        let archive = match archives.entry(dependency.ontology.clone()) {
            std::collections::btree_map::Entry::Occupied(entry) => {
                entry.into_mut()
            },
            std::collections::btree_map::Entry::Vacant(entry) => {
                entry.insert(Arc::new(
                    backend
                        .open(&actor.tenant, &dependency.ontology, None)
                        .await?,
                ))
            },
        };
        match self
            .recheck_archive_dependency(
                actor,
                state,
                facts,
                dependency,
                archive,
                relationships,
            )
            .await
        {
            Err(error)
                if error.downcast_ref::<RemoteError>() ==
                    Some(&RemoteError::Expired) =>
            {
                let generation = archive.generation().to_string();
                let refreshed = backend
                    .open(
                        &actor.tenant,
                        &dependency.ontology,
                        Some(&generation),
                    )
                    .await?;
                ensure!(
                    refreshed.provenance() == archive.provenance(),
                    "GOL dependency source binding changed"
                );
                *archive = Arc::new(refreshed);
                tracing::debug!(
                    event.name = "gol.worker.dependency.reader_refreshed"
                );
                self.recheck_archive_dependency(
                    actor,
                    state,
                    facts,
                    dependency,
                    archive,
                    relationships,
                )
                .await
            },
            result => result,
        }
    }

    async fn recheck_archive_dependency(
        &self,
        actor: &Actor,
        state: &Arc<ExecutionContext>,
        facts: &QueryContext,
        dependency: &Dependency,
        archive: &RemoteArchive,
        relationships: &DecisionProvider<'_>,
    ) -> Result<BTreeSet<Dependency>> {
        let backend = self.backend()?;
        let target = resolve(archive, &dependency.target)?;
        let access = Access {
            route: Route::new(target.clone(), dependency.operation),
            instance: Instance {
                tenant: actor.tenant.clone(),
                owner: owner(&target)?.clone(),
                id: dependency.instance_id.clone().into(),
            },
            destination: backend.profile.metadata_destination.clone(),
            purpose: backend.profile.metadata_purpose.clone(),
        };
        let prepared = if dependency.instance_id == "__schema" {
            snapshot::Snapshot::prepare(snapshot::SnapshotRequest {
                archive,
                access: &access,
                actor,
                state: Arc::clone(state),
                facts,
                authority: &backend.authority,
                context_flow: &backend.profile.context_floor,
            })
            .await?
        } else {
            snapshot::Snapshot::prepare_data(
                snapshot::SnapshotRequest {
                    archive,
                    access: &access,
                    actor,
                    state: Arc::clone(state),
                    facts,
                    authority: &backend.authority,
                    context_flow: &backend.profile.context_floor,
                },
                snapshot::DataSnapshotEvidence::new(
                    &dependency.revision,
                    None,
                )?,
            )
            .await?
        };
        let prepared = prepared.at_consistency(&relationships.consistency);
        let decision = archive
            .authorize_checked(&access, &prepared, relationships)
            .await?;
        if let Decision::Deny(reason) = decision {
            tracing::warn!(
                event.name = "gol.worker.dependency.denied",
                reason = ?reason,
                metadata = dependency.instance_id == "__schema"
            );
            return Err(policy_failure(reason).into());
        }
        ensure!(decision == Decision::Allow, "GOL dependency unavailable");
        Ok(revalidated_reads(
            dependency,
            prepared.obligations().map(|(route, _)| route),
        ))
    }

    pub(crate) async fn runtime_effect(
        &self,
        request: EffectRequest,
        authority: EffectAuthority,
    ) -> Result<EffectResponse, RuntimeError> {
        match request {
            EffectRequest::Complete(request) => {
                let native_authorization =
                    self.complete_effect(&request).await?;
                Ok(EffectResponse {
                    allowed: true,
                    permit: None,
                    receipts: Vec::new(),
                    allowed_reads: None,
                    native_authorization,
                    attachment_grant: None,
                })
            },
            EffectRequest::Begin(request) => {
                request
                    .require_handoff_issuer(authority)
                    .map_err(|_| RuntimeError::Denied)?;
                let mut phase = "admission";
                self.begin_effects(request, &mut phase).await.map_err(|error| {
                    let failure = worker_runtime_failure(&error);
                    tracing::Span::current().record("gol.failure.phase", phase);
                    tracing::warn!(
                        event.name = "gol.worker.effect.denied",
                        phase,
                        reason = ?failure,
                        archive_error = ?error.downcast_ref::<RemoteError>(),
                    );
                    failure
                })
            },
        }
    }

    async fn complete_effect(
        &self,
        request: &CompleteEffects,
    ) -> Result<Option<String>, RuntimeError> {
        let has_owner = self
            .workers
            .entries
            .lock()
            .map_err(|_| RuntimeError::Unavailable)?
            .contains_key(&request.admission);
        if has_owner {
            let worker = self
                .worker(
                    &request.admission,
                    &request.tenant_id,
                    &request.source_object_id,
                )
                .map_err(|_| RuntimeError::Denied)?;
            let lease = worker
                .leases
                .lock()
                .map_err(|_| RuntimeError::Unavailable)?
                .get(&request.context_id)
                .cloned()
                .ok_or(RuntimeError::Denied)?;
            if lease.pipeline != request.pipeline_id ||
                lease.revision != request.pipeline_revision_id ||
                lease.block != request.block_id ||
                lease.archive.generation().to_string() !=
                    request.generation_id
            {
                return Err(RuntimeError::Denied);
            }
        }

        let permits = &self.workers.permits;
        if let Some(store) = &self.native_settlements &&
            !permits
                .is_ordinary(&request.completion)
                .map_err(|_| RuntimeError::Unavailable)?
        {
            let hash =
                request.completion_hash().ok_or(RuntimeError::Denied)?;
            let outcome = store
                .complete(&request.tenant_id, hash, request.succeeded)
                .await
                .map_err(|_| RuntimeError::Unavailable)?;
            let authorization = match outcome {
                NativeSettlement::Confirmed(proof) => Some(proof),
                NativeSettlement::Rejected => None,
                NativeSettlement::Denied => return Err(RuntimeError::Denied),
            };
            // Durable confirmation always precedes releasing a live local
            // gate.
            let _released = permits
                .complete(
                    &request.completion,
                    &request.tenant_id,
                    &request.context_id,
                    request.succeeded,
                    Instant::now(),
                )
                .map_err(|_| RuntimeError::Unavailable)?;
            return Ok(authorization);
        }
        if !has_owner {
            return Err(RuntimeError::Denied);
        }
        permits
            .complete(
                &request.completion,
                &request.tenant_id,
                &request.context_id,
                request.succeeded,
                Instant::now(),
            )
            .map_err(|_| RuntimeError::Unavailable)?
            .map(|outcome| outcome.native_authorization)
            .ok_or(RuntimeError::Denied)
    }

    async fn recheck_effect_binding(
        &self,
        tenant: &str,
        lease: &Lease,
    ) -> Result<()> {
        let binding = self
            .registry
            .clone()
            .get_gol_binding(GetGolBindingRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: lease.pipeline.clone(),
                pipeline_revision_id: lease.revision.clone(),
                block_id: lease.block.clone(),
            })
            .await
            .map_err(|error| match error.code() {
                tonic::Code::FailedPrecondition |
                tonic::Code::NotFound |
                tonic::Code::PermissionDenied |
                tonic::Code::Unauthenticated |
                tonic::Code::InvalidArgument => RuntimeError::Denied,
                _ => RuntimeError::Unavailable,
            })?
            .into_inner();
        ensure!(lease.matches_binding(binding), RuntimeError::Denied);
        Ok(())
    }

    async fn begin_effects(
        &self,
        request: BeginEffects,
        phase: &mut &'static str,
    ) -> Result<EffectResponse> {
        *phase = "effect_request";
        request.validate()?;
        self.validate_attachment_receiver(&request)?;
        *phase = "admission";
        let worker = self.worker(
            &request.admission,
            &request.tenant_id,
            &request.source_object_id,
        )?;
        ensure!(
            !request.attests_input() || worker.resume.is_none(),
            RuntimeError::Denied
        );
        *phase = "effect_boundary";
        let boundary = self.worker_boundary(&worker).await?;
        *phase = "effect_ownership";
        ensure!(
            worker
                .sealed
                .lock()
                .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?
                .as_ref()
                .map_or_else(
                    || worker.accepts_effect(request.native_running.is_some()),
                    |sealed| Ok(request.native_running.is_none() &&
                        request.effects.iter().all(|effect| {
                            effect
                                .is_checkpoint_release(&sealed.transfer_target)
                        })),
                )?,
            "GOL sealed stage only authorizes its broker transfer"
        );

        *phase = "worker_source";
        self.verify_worker(&worker, &request.pipeline_id).await?;
        *phase = "lease_binding";
        let lease = worker
            .leases
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?
            .get(&request.context_id)
            .cloned()
            .context("GOL lease unavailable")?;
        ensure!(
            lease.pipeline == request.pipeline_id &&
                lease.revision == request.pipeline_revision_id &&
                lease.block == request.block_id &&
                lease.archive.generation().to_string() ==
                    request.generation_id,
            "GOL lease unavailable"
        );
        *phase = "native_settlement";
        let native_running =
            self.check_native_running(&worker, &request, &lease).await?;
        *phase = "parent_pipeline";
        if lease.binding_pipeline != lease.pipeline {
            self.verify_pipeline_execute(&worker, &lease.binding_pipeline)
                .await?;
        }
        *phase = "worker_identity";
        let backend = self.backend()?;
        let actor = self
            .actor(&request.tenant_id, &worker.admission.actor.subject_id)
            .await?;
        *phase = "relationship_revision";
        let relationships = backend
            .provider
            .read_snapshot(&actor.subject_id)
            .await
            .ok_or(RuntimeError::Unavailable)?;
        *phase = "dependencies";
        let mut archives = BTreeMap::new();
        let rechecked = self
            .recheck_dependencies(&worker, &mut archives, Some(&relationships))
            .await?;
        let current = match archives.entry(lease.ontology.clone()) {
            std::collections::btree_map::Entry::Occupied(entry) => {
                Arc::clone(entry.get())
            },
            std::collections::btree_map::Entry::Vacant(entry) => Arc::clone(
                entry.insert(Arc::new(
                    backend
                        .open(&request.tenant_id, &lease.ontology, None)
                        .await?,
                )),
            ),
        };
        let mut batch = EffectBatch {
            read_budget: ReadBudget::default(),
            worker: &worker,
            lease: &lease,
            actor: &actor,
            current,
            archives,
            rechecked,
            source_override: None,
        };
        let (mut receipts, allowed_reads) = if request.select_readable {
            let selected = self
                .select_readable(
                    &request.effects,
                    &mut batch,
                    phase,
                    &relationships,
                )
                .await?;
            (vec![None; selected.len()], Some(selected))
        } else {
            (
                self.authorize_effects(
                    &request.effects,
                    &mut batch,
                    phase,
                    &relationships,
                )
                .await?,
                None,
            )
        };
        // A new permit needs the current Registry decision for the original
        // publication, including every pinned capability activation.
        *phase = "live_binding";
        self.recheck_effect_binding(&request.tenant_id, &lease)
            .await?;
        *phase = "embedding_profile";
        self.resolve_embedding_effects(&request, &mut receipts)
            .await?;
        let native_authorization = native_running
            .as_ref()
            .map(|attestation| {
                self.sign_native_running(&worker, &lease, attestation)
            })
            .transpose()?;
        *phase = "release";
        let (permit, attachment_grant) = if let Some(attachment) =
            batch.source_override.as_ref()
        {
            let (permit, grant) = self.mint_attachment_effect(
                &request, &worker, attachment, boundary,
            )?;
            (permit, Some(grant))
        } else if let (Some(store), Some(attestation), Some(authorization)) = (
            &self.native_settlements,
            native_running.as_ref(),
            native_authorization.as_deref(),
        ) {
            ensure!(
                worker.covers_native_pending_window(Instant::now()),
                RuntimeError::Denied
            );
            let id = Uuid::new_v4();
            let hash = request
                .completion_hash(&id.simple().to_string())
                .ok_or(RuntimeError::Invalid)?;
            let reserved = store
                .reserve(attestation.reservation(hash, authorization))
                .await
                .map_err(|_| RuntimeError::Unavailable)?;
            ensure!(reserved, RuntimeError::Denied);

            // The durable clock starts before the local hold. Until both
            // exist the worker gate is held here and no permit leaves Gateway.
            let issued = if worker.covers_native_pending_window(Instant::now())
            {
                self.workers.permits.begin_reserved_native(
                    &request.tenant_id,
                    &request.context_id,
                    Arc::clone(&worker.invalid),
                    boundary,
                    id,
                )
            } else {
                Err(RuntimeError::Denied.into())
            };
            if issued.is_err() {
                let _rejected = store
                    .complete(&request.tenant_id, hash, false)
                    .await
                    .map_err(|_| RuntimeError::Unavailable)?;
            }
            (issued?, None)
        } else {
            (
                self.workers.permits.begin(
                    &request.tenant_id,
                    &request.context_id,
                    Arc::clone(&worker.invalid),
                    boundary,
                    self.workers
                        .permits
                        .worker_start(Instant::now(), worker.expires)?,
                    native_authorization.clone(),
                )?,
                None,
            )
        };
        let mut history = worker
            .effects
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effect history unavailable"))?;
        if let Some((attestation, authorization)) =
            native_running.zip(native_authorization)
        {
            *history = EffectHistory::NativeRunning {
                context_id: request.context_id.clone(),
                transfer_target: attestation.target.to_owned(),
                authorization_hash: Sha256::digest(authorization.as_bytes())
                    .into(),
            };
        } else if matches!(*history, EffectHistory::Pristine) {
            *history = EffectHistory::Ordinary;
        }
        Ok(EffectResponse {
            allowed: true,
            permit: Some(permit),
            receipts,
            allowed_reads,
            native_authorization: None,
            attachment_grant,
        })
    }

    /// A denial can remove one read, but its control flow still belongs to
    /// the calculation. All released reads must pass at the resulting label.
    async fn select_readable(
        &self,
        effects: &[RequestedEffect],
        batch: &mut EffectBatch<'_>,
        phase: &mut &'static str,
        relationships: &DecisionProvider<'_>,
    ) -> Result<Vec<bool>> {
        let context = &batch.worker.admission.context;
        let initial_label = context.current_label()?;
        let mut epoch = initial_label.clone();
        let mut selected = Vec::with_capacity(effects.len());
        for effect in effects {
            let decision = self
                .authorize_effects(
                    std::slice::from_ref(effect),
                    batch,
                    phase,
                    relationships,
                )
                .await;
            let allowed =
                candidate_allowed(decision, phase, &mut batch.rechecked)?;
            selected.push(allowed);
            let current = context.current_label()?;
            if current != epoch {
                batch.rechecked = self
                    .recheck_dependencies(
                        batch.worker,
                        &mut batch.archives,
                        Some(relationships),
                    )
                    .await?;
                epoch = context.current_label()?;
            }
        }
        if epoch != initial_label {
            for (effect, allowed) in effects.iter().zip(&selected) {
                if *allowed {
                    self.authorize_effects(
                        std::slice::from_ref(effect),
                        batch,
                        phase,
                        relationships,
                    )
                    .await?;
                }
            }
            ensure!(
                context.current_label()? == epoch,
                "GOL selected reads changed their release label"
            );
        }
        tracing::debug!(
            event.name = "gol.worker.read_selection",
            candidates = effects.len(),
            approved = selected.iter().filter(|allowed| **allowed).count()
        );
        Ok(selected)
    }

    async fn authorize_effects(
        &self,
        effects: &[RequestedEffect],
        batch: &mut EffectBatch<'_>,
        phase: &mut &'static str,
        relationships: &DecisionProvider<'_>,
    ) -> Result<Vec<Option<String>>> {
        batch.source_override = if effects
            .iter()
            .any(|effect| effect.related_resource.is_some())
        {
            let [effect] = effects else {
                anyhow::bail!(RuntimeError::Invalid);
            };
            effect.subject()?;
            ensure!(
                batch.lease.targets.contains(&effect.target),
                RuntimeError::Denied
            );
            let requested = effect
                .related_resource
                .as_ref()
                .context(RuntimeError::Invalid)?;
            *phase = "related_resource";
            Some(self.admit_related_resource(requested, batch).await?)
        } else {
            None
        };
        let backend = self.backend()?;
        let EffectBatch {
            worker,
            lease,
            actor,
            ref source_override,
            ..
        } = *batch;
        let current = batch.current.as_ref();
        *phase = "effect_reader";
        let same_generation =
            current.generation() == lease.archive.generation();
        let pinned = if same_generation {
            ensure!(
                current.provenance().is_some_and(|provenance| {
                    provenance.source_revision.as_ref() ==
                        lease.source_revision
                }),
                "GOL source binding changed"
            );
            current
        } else {
            ensure!(lease.archive.is_live(), RemoteError::Expired);
            &lease.archive
        };
        let mut checked = Vec::with_capacity(effects.len());
        let mut root_indices = Vec::with_capacity(effects.len());
        let transfer_source = source_override.as_ref().map_or(
            worker.admission.input.source_object_id.as_ref(),
            |dependent| dependent.dependency.instance_id.as_str(),
        );
        let transfer_revision = source_override
            .as_ref()
            .map_or(worker.admission.input.revision.as_ref(), |dependent| {
                dependent.dependency.revision.as_str()
            });
        let mut writes = Vec::new();
        let mut provisioned = false;
        let mut source_digest = None;
        let mut outcome = worker.admission.context.current_label()?;
        for effect in effects {
            *phase = "provenance";
            ensure!(
                lease.targets.contains(&effect.target),
                "GOL target not bound"
            );
            let operation = Operation::from(effect.operation);
            let subject = effect.subject()?;
            let source_transfer =
                matches!(subject, EffectSubject::SourceTransfer);

            let instance_id = match subject {
                EffectSubject::Concrete(id) => id.into(),
                EffectSubject::SourceTransfer => {
                    let digest = source_digest.get_or_insert_with(|| {
                        Sha256::digest(transfer_source.as_bytes())
                    });
                    source_instance_id(
                        digest,
                        &effect.target,
                        &effect.destination,
                        &effect.purpose,
                    )?
                },
            };

            let target = resolve(pinned, &effect.target)?;
            let projected = if effect.read_fields.is_some() {
                ensure!(
                    matches!(target, Reference::Symbol(_)),
                    "GOL record projection requires a symbol"
                );
                Some(effect.read_fields()?)
            } else {
                None
            };
            let access = Access {
                route: Route::new(target.clone(), operation),
                instance: Instance {
                    tenant: actor.tenant.clone(),
                    owner: owner(&target)?.clone(),
                    id: instance_id,
                },
                destination: effect.destination.parse()?,
                purpose: effect.purpose.parse()?,
            };
            let receipt = match (&effect.receipt, &effect.proposal) {
                (Some(receipt), Some(value)) => Some(
                    backend
                        .signer
                        .as_ref()
                        .context("GOL provenance unavailable")?
                        .verify_in_batch(
                            receipt,
                            &actor.tenant,
                            &access.instance.id,
                            value,
                            &mut batch.read_budget,
                        )?,
                ),
                (None, _)
                    if operation == Operation::Write || source_transfer =>
                {
                    None
                },
                _ => anyhow::bail!("GOL value provenance required"),
            };
            let receipt_flow = if let Some(receipt) = receipt {
                ensure!(
                    receipt.target == target,
                    "GOL provenance target mismatch"
                );
                let before = worker.admission.context.current_label()?;
                worker.admission.context.include_input(&receipt.flow)?;
                if worker.admission.context.current_label()? != before {
                    *phase = "retained_dependencies";
                    batch.rechecked = self
                        .recheck_dependencies(
                            worker,
                            &mut batch.archives,
                            relationships.is_pinned().then_some(relationships),
                        )
                        .await?;
                }
                *phase = "receipt_dependencies";
                // Native prototypes are private to the published resolver.
                // A receipt predating producer binding cannot authorize
                // ranking.
                if effect.destination == "identity_state" {
                    ensure!(
                        receipt.lineage.as_ref().is_some_and(|origin| origin
                            .produced_by(
                                &lease.pipeline,
                                &lease.revision,
                                &lease.block
                            )),
                        RuntimeError::Denied
                    );
                }
                let mut prerequisites = ReadSet::default();
                for dependency in &receipt.dependencies {
                    if !batch.rechecked.contains(dependency) {
                        let dependency_label =
                            worker.admission.context.current_label()?;
                        let reads = self
                            .recheck_dependency(
                                actor,
                                &worker.admission.context,
                                &worker.current_facts(),
                                dependency,
                                &mut batch.archives,
                                relationships,
                            )
                            .await?;
                        prerequisites.add(reads.into_iter().filter(
                            |read| !receipt.dependencies.contains(read),
                        ))?;
                        if worker.admission.context.current_label()? !=
                            dependency_label
                        {
                            batch.rechecked.clear();
                        } else {
                            batch.rechecked.insert(dependency.clone());
                        }
                    }
                }
                *phase = "provenance_budget";
                prerequisites.reads.extend(receipt.dependencies);
                drop(worker.retain_dependencies(prerequisites.reads)?);
                *phase = "provenance";
                Some(receipt.flow)
            } else {
                None
            };
            if source_transfer {
                provisioned |= backend
                    .provider
                    .ensure_source_instance(
                        &access.instance,
                        transfer_source,
                        &actor.subject_id,
                        &lease.ontology,
                    )
                    .await?;
            }
            // Opaque cross-calculation native state cannot be reclassified by
            // a request.
            if effect.destination == "identity_state" {
                // Every persisted prototype is a concrete GOL value. Reads
                // require authenticated provenance, then the ordinary live
                // policy and IFC gates below still decide its disclosure.
                ensure!(
                    operation == Operation::Write || receipt_flow.is_some(),
                    "GOL identity provenance unavailable"
                );
            }
            if effect.destination == "causal_state" &&
                (!matches!(target, Reference::Symbol(_)) ||
                    (operation != Operation::Write &&
                        !(operation == Operation::Read &&
                            receipt_flow.is_some())))
            {
                worker
                    .admission
                    .context
                    .include_input(&backend.profile.shared_state_floor)?;
                anyhow::bail!("GOL causal-state provenance unavailable");
            }
            if operation == Operation::Read &&
                receipt_flow.is_some() &&
                matches!(target, Reference::Symbol(_))
            {
                // Root access does not confer access to the consumed fields.
                let fields = match projected {
                    Some(fields) => fields,
                    None => effect.read_fields()?,
                };
                for name in fields {
                    let field_target = galadril_ontology::FieldRef::new(
                        access.instance.owner.clone(),
                        name.parse()?,
                    );
                    let field_access = access_on_route(
                        &access,
                        Route::new(field_target, Operation::Read),
                    );
                    checked.push(field_access);
                }
            }
            if operation == Operation::Write {
                *phase = "write_instance";
                let proposal = effect
                    .proposal
                    .as_ref()
                    .context("GOL proposal required")?;
                ensure!(
                    matches!(target, Reference::Symbol(_)),
                    "GOL partial replacement needs authoritative state"
                );
                let prepared = snapshot::Snapshot::prepare_data(
                    snapshot::SnapshotRequest {
                        archive: pinned,
                        access: &access,
                        actor,
                        state: Arc::clone(&worker.admission.context),
                        facts: &worker.current_facts(),
                        authority: &backend.authority,
                        context_flow: &backend.profile.context_floor,
                    },
                    snapshot::DataSnapshotEvidence::new(
                        transfer_revision,
                        receipt_flow.as_ref(),
                    )?,
                )
                .await?;
                provisioned |= backend
                    .provider
                    .ensure_source_instance(
                        &access.instance,
                        &worker.admission.input.source_object_id,
                        &actor.subject_id,
                        &lease.ontology,
                    )
                    .await?;
                writes.push((
                    effect,
                    access_on_route(&access, access.route.clone()),
                    proposal,
                    target,
                    prepared,
                    receipt_flow.is_some(),
                ));
            }
            // Receipt order follows the request; later observations only
            // append.
            root_indices.push(checked.len());
            checked.push(access);
        }
        // A newly provisioned instance may not exist at the initial revision.
        // Reauthorize the retained union and all proposal and effect routes
        // at one exact post-provisioning revision before minting any receipt.
        let fresh;
        let relationships = if provisioned {
            *phase = "provisioned_revision";
            fresh = backend
                .provider
                .read_snapshot(&actor.subject_id)
                .await
                .ok_or(RuntimeError::Unavailable)?;
            self.recheck_dependencies(
                worker,
                &mut batch.archives,
                Some(&fresh),
            )
            .await?;
            &fresh
        } else {
            relationships
        };
        if let Some(active) = batch.archives.get(&lease.ontology) {
            ensure!(
                active.generation() == current.generation() &&
                    active.provenance() == current.provenance(),
                RuntimeError::Unavailable
            );
        }
        for (effect, access, proposal, target, prepared, verified) in writes {
            let mut prepared =
                prepared.at_consistency(&relationships.consistency);
            *phase = "write_invariant";
            let contract = pinned
                    .invariant_contract_checked(
                        &access,
                        &prepared,
                        relationships,
                    )
                    .await
                    .map_err(|error| match error {
                        InvariantContractError::Denied(reason) => {
                            tracing::warn!(
                                event.name = "gol.worker.invariant.denied",
                                reason = ?reason,
                                write_scope = if effect.destination == "identity_state"
                                    && effect.purpose == "identity_resolution" {
                                    "identity_state"
                                } else {
                                    "other"
                                },
                                input_receipt = if verified {
                                    "verified"
                                } else {
                                    "fresh"
                                },
                                reader = if same_generation {
                                    "same_generation"
                                } else {
                                    "pinned"
                                },
                            );
                            anyhow::Error::from(policy_failure(reason))
                        },
                        InvariantContractError::Archive(error) => error.into(),
                    })?;
            *phase = "write_proposal_fields";
            let fields = proposal
                .as_object()
                .context("GOL record proposal required")?
                .keys()
                .map(|name| name.parse())
                .collect::<Result<BTreeSet<Name>, _>>()?;
            prepared
                .proposed_fields(pinned, &fields, owner(&target)?)
                .await?;
            *phase = "write_proposal_projection";
            let metadata_access =
                backend.metadata_access(&actor.tenant, target.clone())?;
            let metadata =
                snapshot::Snapshot::prepare(snapshot::SnapshotRequest {
                    archive: pinned,
                    access: &metadata_access,
                    actor,
                    state: Arc::clone(&worker.admission.context),
                    facts: &worker.current_facts(),
                    authority: &backend.authority,
                    context_flow: &backend.profile.context_floor,
                })
                .await?
                .at_consistency(&relationships.consistency);
            let projection =
                metadata.projection(metadata_access, fields.clone())?;
            let pair = snapshot::Pair {
                metadata,
                data: prepared,
            };
            let options = worker_json_options();
            let mappings = galadril_registry::gol::registered_json_mappings()?;
            *phase = "write_proposal_validation";
            pinned
                .validate_proposal_for(
                    &ExportRequest {
                        projection: &projection,
                        part: SchemaPart::Value,
                        options: &options,
                        mappings: &mappings,
                    },
                    proposal,
                    &access,
                    &pair,
                    relationships,
                    &business::Business::new(contract, proposal),
                )
                .await
                .inspect_err(|error| {
                    tracing::warn!(
                        event.name = "gol.worker.write_contract.denied",
                        reason = ?error
                    );
                })?;
            for field in fields {
                let field_target = galadril_ontology::FieldRef::new(
                    access.instance.owner.clone(),
                    field,
                );
                let field_access = access_on_route(
                    &access,
                    Route::new(field_target, Operation::Write),
                );
                checked.push(field_access);
            }
        }
        *phase = "write_visibility";
        // Workers observe commit/error status directly. Require its read route
        // as well as its label; a blind write grant cannot authorize that
        // result.
        let observations = checked
            .iter()
            .filter(|access| access.route.operation == Operation::Write)
            .map(|access| {
                access_on_route(
                    access,
                    Route::new(access.route.target.clone(), Operation::Read),
                )
            })
            .collect::<Vec<_>>();
        checked.extend(observations);
        // Only static labels are common to instances of the same route.
        // Every concrete access below still requires an independent decision.
        let mut routes = BTreeSet::new();
        for access in &checked {
            if routes.insert(&access.route) {
                for descriptor in
                    pinned.requirements(&access.route).await?.values()
                {
                    outcome = outcome
                        .join(descriptor.flow())
                        .join(descriptor.control_flow());
                }
                if !same_generation {
                    let target = resolve(
                        current,
                        &reference_key(&access.route.target),
                    )?;
                    let route = Route::new(target, access.route.operation);
                    for descriptor in
                        current.requirements(&route).await?.values()
                    {
                        outcome = outcome
                            .join(descriptor.flow())
                            .join(descriptor.control_flow());
                    }
                }
            }
        }
        // Account for all results and control inputs before testing any
        // destination.
        *phase = "outcome_flow";
        worker.admission.context.include_input(&outcome)?;
        let mut observed = ReadSet::default();
        for access in &checked {
            observed.add(
                Self::check_effect_policy(
                    batch,
                    backend,
                    pinned,
                    access,
                    CheckedArchive::Pinned,
                    relationships,
                    phase,
                )
                .await?,
            )?;
            if same_generation {
                continue;
            }
            // A newly published policy must also approve an already pinned
            // type reader.
            *phase = "active_snapshot";
            let current_target =
                resolve(current, &reference_key(&access.route.target))?;
            let current_owner = owner(&current_target)?.clone();
            let current_access = Access {
                route: Route::new(current_target, access.route.operation),
                instance: Instance {
                    tenant: access.instance.tenant.clone(),
                    owner: current_owner,
                    id: access.instance.id.clone(),
                },
                destination: access.destination.clone(),
                purpose: access.purpose.clone(),
            };
            observed.add(
                Self::check_effect_policy(
                    batch,
                    backend,
                    current,
                    &current_access,
                    CheckedArchive::Active,
                    relationships,
                    phase,
                )
                .await?,
            )?;
        }
        if let [effect] = effects &&
            let Some(requested) = &effect.related_resource &&
            let Some(source) = source_override.as_ref()
        {
            *phase = "related_resource_bytes";
            self.verify_related_resource_bytes(requested, actor, source)
                .await?;
        }
        *phase = "read_provenance";
        let flow = worker.admission.context.current_label()?;
        let dependencies = {
            *phase = "provenance_budget";
            let retained = worker.retain_dependencies(observed.reads)?;
            *phase = "sign_receipts";
            if !effects.iter().any(|effect| {
                Operation::from(effect.operation) == Operation::Write ||
                    effect.handoff.is_some()
            }) {
                return Ok(vec![None; effects.len()]);
            }
            retained.clone()
        };
        let lineage = worker_origin(worker, lease, actor)?;
        let generation = pinned.generation().to_string();
        issue_effect_receipts(
            backend.signer.as_ref(),
            effects,
            &checked,
            root_indices,
            EffectAttestation {
                tenant: &actor.tenant,
                generation: &generation,
                source_revision: &lease.source_revision,
                flow: &flow,
                dependencies: &dependencies,
                lineage: &lineage,
            },
        )
    }

    /// Checks one admitted concrete route against one verified policy archive.
    async fn check_effect_policy(
        batch: &EffectBatch<'_>,
        backend: &super::Backend,
        archive: &RemoteArchive,
        access: &Access,
        view: CheckedArchive,
        relationships: &DecisionProvider<'_>,
        phase: &mut &'static str,
    ) -> Result<BTreeSet<Dependency>> {
        let (snapshot_phase, decision_phase, archive_name) = match view {
            CheckedArchive::Pinned => {
                ("pinned_snapshot", "pinned_policy", "pinned")
            },
            CheckedArchive::Active => {
                ("active_snapshot", "active_policy", "active")
            },
        };
        *phase = snapshot_phase;
        let worker = batch.worker;
        let source_revision =
            batch.source_override.as_ref().map_or(
                worker.admission.input.revision.as_ref(),
                |dependent| dependent.dependency.revision.as_str(),
            );
        let prepared = snapshot::Snapshot::prepare_data(
            snapshot::SnapshotRequest {
                archive,
                access,
                actor: batch.actor,
                state: Arc::clone(&worker.admission.context),
                facts: &worker.current_facts(),
                authority: &backend.authority,
                context_flow: &backend.profile.context_floor,
            },
            snapshot::DataSnapshotEvidence::new(source_revision, None)?,
        )
        .await?
        .at_consistency(&relationships.consistency);

        *phase = decision_phase;
        if let Decision::Deny(reason) = archive
            .authorize_checked(access, &prepared, relationships)
            .await?
        {
            tracing::warn!(
                event.name = "gol.worker.policy.denied",
                archive = archive_name,
                reader_live = archive.is_live(),
                operation = ?access.route.operation,
                reason = ?reason,
            );
            return Err(policy_failure(reason).into());
        }
        let mut reads = BTreeSet::new();
        retain_reads(
            &mut reads,
            &batch.lease.ontology,
            &access.instance.id,
            source_revision,
            prepared.obligations().map(|(route, _)| route),
        );
        Ok(reads)
    }

    async fn worker_boundary(
        &self,
        worker: &Worker,
    ) -> Result<tokio::sync::OwnedMutexGuard<()>> {
        match tokio::time::timeout(
            Duration::from_secs(31),
            Arc::clone(&worker.gate).lock_owned(),
        )
        .await
        {
            Ok(boundary) => Ok(boundary),
            Err(_) => {
                worker.invalid.store(true, Ordering::Release);
                self.workers.permits.reap(Instant::now())?;
                anyhow::bail!("GOL calculation outcome unavailable")
            },
        }
    }
}

fn worker_origin(
    worker: &Worker,
    lease: &Lease,
    actor: &Actor,
) -> Result<LineageOrigin> {
    Ok(LineageOrigin {
        issuer: actor.issuer.to_string(),
        subject_id: actor.subject_id.to_string(),
        source_object_id: worker.admission.input.source_object_id.to_string(),
        source_revision: worker.admission.input.revision.to_string(),
        source_marker: worker.source_marker,
        pipeline_id: lease.pipeline.clone(),
        pipeline_revision_id: lease.revision.clone(),
        producer_block: Some(lease.block.clone()),
        pins: worker
            .pins
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL runtime unavailable"))?
            .clone(),
        handoff: None,
    })
}

/// Provenance from the completed authorization pass and its retained inputs.
#[derive(Clone, Copy)]
struct EffectAttestation<'a> {
    tenant: &'a str,
    generation: &'a str,
    source_revision: &'a str,
    flow: &'a Flow,
    dependencies: &'a BTreeSet<Dependency>,
    lineage: &'a LineageOrigin,
}

/// Issues receipts for approved write and handoff roots in request order.
fn issue_effect_receipts(
    signer: Option<&ReceiptSigner>,
    effects: &[RequestedEffect],
    checked: &[Access],
    root_indices: Vec<usize>,
    attestation: EffectAttestation<'_>,
) -> Result<Vec<Option<String>>> {
    ensure!(effects.len() == root_indices.len(), RuntimeError::Invalid);
    let mut batch = signer.map(ReceiptSigner::batch);
    let pending = effects
        .iter()
        .zip(root_indices)
        .map(|(effect, root_index)| {
            let access = checked
                .get(root_index)
                .context("GOL checked root unavailable")?;
            let mut handoff_lineage;
            let (value, lineage) = if let Some(handoff) = &effect.handoff {
                handoff_lineage = attestation.lineage.clone();
                handoff_lineage.handoff = Some(handoff.clone());
                (&serde_json::Value::Null, &handoff_lineage)
            } else if access.route.operation == Operation::Write {
                (
                    effect
                        .proposal
                        .as_ref()
                        .context("GOL proposal required")?,
                    attestation.lineage,
                )
            } else {
                return Ok(None);
            };

            batch
                .as_mut()
                .context("GOL signing unavailable")?
                .prepare(
                    &ReceiptScope {
                        tenant: attestation.tenant,
                        target: &access.route.target,
                        instance_id: &access.instance.id,
                        generation: attestation.generation,
                        source_revision: attestation.source_revision,
                        dependencies: attestation.dependencies,
                        lineage: Some(lineage),
                    },
                    attestation.flow,
                    value,
                )
                .map(Some)
        })
        .collect::<Result<Vec<_>>>()?;
    pending
        .into_iter()
        .map(|item| item.map(|receipt| receipt.publish()).transpose())
        .collect()
}

fn candidate_allowed<T>(
    decision: Result<T>,
    phase: &str,
    rechecked: &mut BTreeSet<Dependency>,
) -> Result<bool> {
    match decision {
        Ok(_) => Ok(true),
        Err(error)
            if error.downcast_ref::<RuntimeError>() ==
                Some(&RuntimeError::Denied) &&
                matches!(
                    phase,
                    "pinned_policy" | "active_policy" | "receipt_dependencies"
                ) =>
        {
            // A later denial may precede retention of prerequisites for
            // earlier inputs. Never carry those partial checks to the next
            // candidate, even when the effective label stayed constant.
            rechecked.clear();
            Ok(false)
        },
        Err(error) => Err(error),
    }
}

/// Bound newly discovered prerequisite closures before retaining the union.
#[derive(Default)]
struct ReadSet {
    reads: BTreeSet<Dependency>,
    bytes: usize,
}

impl ReadSet {
    fn add(
        &mut self,
        reads: impl IntoIterator<Item = Dependency>,
    ) -> Result<()> {
        for read in reads {
            if self.reads.contains(&read) {
                continue;
            }
            self.bytes = self.bytes.saturating_add(read.size());
            ensure!(
                self.reads.len() < super::receipts::MAX_LIVE_CHECKS &&
                    self.bytes <= super::receipts::MAX_LIVE_BYTES,
                RuntimeError::Unavailable
            );
            self.reads.insert(read);
        }
        Ok(())
    }
}

fn revalidated_reads<'a>(
    dependency: &Dependency,
    routes: impl IntoIterator<Item = &'a Route>,
) -> BTreeSet<Dependency> {
    let mut reads = BTreeSet::new();
    if dependency.instance_id != "__schema" {
        retain_reads(
            &mut reads,
            &dependency.ontology,
            &dependency.instance_id,
            &dependency.revision,
            routes,
        );
        reads.remove(dependency);
    }
    reads
}

fn retain_reads<'a>(
    observed: &mut BTreeSet<Dependency>,
    ontology: &str,
    instance: &str,
    revision: &str,
    routes: impl IntoIterator<Item = &'a Route>,
) {
    for route in routes {
        if route.operation == Operation::Read {
            observed.insert(Dependency {
                ontology: ontology.to_owned(),
                target: reference_key(&route.target),
                instance_id: instance.to_owned(),
                revision: revision.to_owned(),
                operation: Operation::Read,
            });
        }
    }
}

fn access_on_route(access: &Access, route: Route) -> Access {
    Access {
        route,
        instance: access.instance.clone(),
        destination: access.destination.clone(),
        purpose: access.purpose.clone(),
    }
}

pub(super) fn reference_key(reference: &Reference) -> String {
    match reference {
        Reference::Symbol(symbol) => {
            galadril_registry::gol_service::symbol_key(symbol)
        },
        Reference::Field(field) => format!(
            "{}.{}",
            galadril_registry::gol_service::symbol_key(&field.owner),
            field.name
        ),
        _ => String::new(),
    }
}

fn verify_channel_key(
    key: &ring::hmac::Key,
    encoded: &str,
    domain: &[u8],
) -> bool {
    let Some(candidate) = parse_worker_key(encoded) else {
        return false;
    };
    // Ring performs the comparison in constant time without exposing keys.
    let proposed = ring::hmac::sign(
        &ring::hmac::Key::new(ring::hmac::HMAC_SHA256, &candidate),
        domain,
    );
    ring::hmac::verify(key, domain, proposed.as_ref()).is_ok()
}

fn parse_worker_key(encoded: &str) -> Option<[u8; 32]> {
    let bytes: &[u8; 64] = encoded.as_bytes().try_into().ok()?;
    let (pairs, _) = bytes.as_chunks::<2>();
    let mut candidate = [0; 32];

    for (slot, [high, low]) in candidate.iter_mut().zip(pairs) {
        let high = char::from(*high).to_digit(16)?;
        let low = char::from(*low).to_digit(16)?;
        *slot = u8::try_from((high << 4) | low).ok()?;
    }

    Some(candidate)
}

#[cfg(test)]
#[path = "../../../../tests/support/gol_effects/fixtures.rs"]
mod live_effect_tests;

#[cfg(test)]
mod tests {
    use std::task::Poll;

    use galadril_ontology::Classification;
    use galadril_ontology::authorization::Clearance;

    use super::*;
    use crate::application::ports::user_directory::{
        UserDirectory, UserStatus,
    };
    use crate::application::test_support::{
        AuthorizationDecision, TestAuthorization,
    };
    use crate::application::usecases::iam_admin::tests::MemoryIamStore;
    use crate::application::usecases::identity::IdentityService;

    const TENANT: &str = "tenant_a";
    const SOURCE: &str = "raw:tenant_a/input";
    const PIPELINE: &str = "test_pipeline";
    const REVISION: &str = "test_revision";
    const BLOCK: &str = "test_block";

    #[derive(Default)]
    struct IdentityProbe {
        calls: std::sync::atomic::AtomicUsize,
        suspended: AtomicBool,
    }

    #[async_trait::async_trait]
    impl UserDirectory for IdentityProbe {
        async fn get_user_status(
            &self,
            tenant: &str,
            user: &str,
        ) -> Result<UserStatus> {
            assert_eq!(tenant, TENANT);
            assert_eq!(user, "reader");
            self.calls.fetch_add(1, Ordering::Relaxed);
            if self.suspended.load(Ordering::Relaxed) {
                std::future::pending().await
            } else {
                Ok(UserStatus::Disabled)
            }
        }
    }

    fn runtime_fixture(
        directory: Arc<IdentityProbe>,
    ) -> Result<(GolService, String, Arc<Worker>)> {
        let service = GolService {
            registry: galadril_registry::grpc::registry_client(
                "http://127.0.0.1:9",
            )?,
            identity: Arc::new(IdentityService::new(directory)),
            iam: Arc::new(MemoryIamStore::default()),
            auth: TestAuthorization::new(AuthorizationDecision::Deny),
            backend: None,
            admissions: super::super::admission::AdmissionRegistry::new(
                8,
                Duration::from_secs(30),
            )?,
            workers: Workers::new()?,
            partition_readers: std::sync::OnceLock::new(),
            analytics_causal: std::sync::OnceLock::new(),
            native_settlements: None,
        };
        let now = Instant::now();
        let token = service.admissions.admit(
            Actor {
                issuer: "fixture_issuer".into(),
                tenant: TENANT.into(),
                subject_type: "user".into(),
                subject_id: "reader".into(),
                cedar: "IAM::User::\"reader\"".parse()?,
                clearance: Clearance::new(Classification::Restricted),
            },
            VerifiedInput {
                source_object_id: SOURCE.into(),
                revision: "fixture_etag".into(),
                flow: Flow::new(Classification::Public),
            },
            now,
        )?;
        let worker = Arc::new(Worker {
            detached: false,
            ingress_route: None,
            admission: service
                .admissions
                .resolve(&token, TENANT, SOURCE, now)?
                .context("Fixture admission missing")?,
            gate: Arc::new(AsyncMutex::new(())),
            invalid: Arc::new(AtomicBool::new(false)),
            effects: Mutex::new(EffectHistory::Pristine),
            facts: QueryContext::default(),
            leases: Mutex::new(BTreeMap::new()),
            dependencies: Mutex::new(BTreeSet::new()),
            pins: Mutex::new(BTreeMap::new()),
            source_marker: [0; 32],
            resume: Some(ResumedScope {
                key: [0; 32],
                command_id: Uuid::from_u128(42),
                proof_hash: [1; 32],
                exact_handoff: true,
                producer: None,
                pipeline: PIPELINE.into(),
                revision: REVISION.into(),
                block: BLOCK.into(),
            }),
            sealed: Mutex::new(None),
            expires: now
                .checked_add(Duration::from_secs(30))
                .context("Fixture clock overflow")?,
        });
        service
            .workers
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("Fixture worker registry poisoned"))?
            .insert(token.clone(), Arc::clone(&worker));
        Ok((service, token, worker))
    }

    fn runtime_request(token: &str) -> RuntimeRequest {
        RuntimeRequest {
            tenant_id: TENANT.into(),
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: REVISION.into(),
            block_id: BLOCK.into(),
            source_object_id: SOURCE.into(),
            admission: token.into(),
            metadata_target: None,
        }
    }

    #[tokio::test]
    async fn partition_reads_keep_the_runtime_future_bounded() -> Result<()> {
        use super::super::runtime::{PartitionRead, PartitionRequest};

        let (service, token, _worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let read = service.runtime_partition(PartitionRequest {
            tenant_id: TENANT.into(),
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: REVISION.into(),
            block_id: BLOCK.into(),
            source_object_id: SOURCE.into(),
            admission: token,
            context_id: "context".into(),
            partition_read: PartitionRead::Scope,
        });
        let bytes = std::mem::size_of_val(&read);
        assert!(
            bytes <= 16 * 1024,
            "Partition future occupies {bytes} bytes"
        );
        Ok(())
    }

    #[test]
    fn published_delivery_locator_survives_restart_but_never_changes_scope()
    -> Result<()> {
        use crate::domain::upload::{Session, State};
        let signer = ReceiptSigner::new(&[21; 32])?;
        let locator = signer.ingress_locator(TENANT, SOURCE, "delegation")?;
        assert_eq!(locator.len(), 32);
        assert_eq!(
            locator,
            ReceiptSigner::new(&[21; 32])?.ingress_locator(
                TENANT,
                SOURCE,
                "delegation"
            )?
        );
        assert_ne!(
            locator,
            signer.ingress_locator(TENANT, SOURCE, "another")?
        );
        let mut session = Session::fixture();
        session.tenant = TENANT.into();
        session.object = "tenant_a/input".into();
        session.object_etag = "revision".into();
        session.route.pipeline_id = PIPELINE.into();
        session.route.revision_id = REVISION.into();
        session.route.symbol_key = "input".into();
        session.route.block_id = BLOCK.into();
        session.delivery_hash = Sha256::digest(locator.as_bytes()).to_vec();
        let mut request = runtime_request(&locator);
        request.metadata_target = Some("input".into());
        let matches = |s: &Session, r: &RuntimeRequest| {
            delivery::locator(r).is_some_and(|locator| locator.matches(s))
        };
        for state in [State::Publishing, State::Published] {
            session.state = state;
            assert!(matches(&session, &request));
        }
        session.state = State::Cancelled;
        assert!(!matches(&session, &request));
        session.state = State::Published;
        request.pipeline_revision_id = "foreign".into();
        assert!(!matches(&session, &request));
        request.pipeline_revision_id = REVISION.into();
        request.admission = Uuid::new_v4().simple().to_string();
        assert!(!matches(&session, &request));
        Ok(())
    }

    #[tokio::test]
    async fn revoked_acquisition_retires_only_an_authenticated_delivery()
    -> Result<()> {
        use crate::application::ports::upload_journal::fixture::Journal;
        use crate::application::usecases::uploads::{
            GuardedJournal, SourceGuard,
        };
        use crate::domain::upload::{Session, State};

        struct Revoked;
        #[async_trait::async_trait]
        impl SourceGuard for Revoked {
            async fn active(&self, _: &Session) -> Result<bool> {
                Ok(false)
            }
        }

        let directory = Arc::new(IdentityProbe::default());
        let (service, local, _) = runtime_fixture(Arc::clone(&directory))?;
        let journal = Arc::new(Journal::default());
        let readers = Arc::new(GuardedJournal::new(Arc::clone(&journal) as _));
        let service = service.with_ingress_journal(Arc::clone(&readers) as _);
        let locator = Uuid::new_v4().simple().to_string();
        let request = || {
            let mut request = runtime_request(&locator);
            request.metadata_target = Some("input".into());
            request
        };
        let facts = QueryContext::default();
        let mut row = Session::fixture();
        row.tenant = TENANT.into();
        row.owner = "reader".into();
        row.issuer = "acquisition:weather:3".into();
        row.object = "tenant_a/input".into();
        row.object_etag = "version".into();
        row.route.pipeline_id = PIPELINE.into();
        row.route.revision_id = REVISION.into();
        row.route.block_id = BLOCK.into();
        row.route.symbol_key = "input".into();
        row.state = State::Published;
        row.delivery_hash = Sha256::digest(locator.as_bytes()).to_vec();
        row.context_hash =
            crate::application::ports::upload_policy::context_hash(&facts)?;
        journal.reserve(&row, &facts).await?;

        assert!(matches!(
            service.runtime_open(request()).await,
            Err(RuntimeError::Unavailable)
        ));
        readers.bind(Arc::new(Revoked))?;
        assert!(!readers.is_admitted(TENANT, &row.object).await?);
        for change in [
            |r: &mut RuntimeRequest| r.admission = "0".repeat(32),
            |r: &mut RuntimeRequest| r.source_object_id.push('x'),
            |r: &mut RuntimeRequest| r.block_id.push('x'),
            |r: &mut RuntimeRequest| r.pipeline_revision_id.push('x'),
            |r: &mut RuntimeRequest| r.metadata_target = Some("other".into()),
        ] {
            let mut invalid = request();
            change(&mut invalid);
            assert!(matches!(
                service.runtime_open(invalid).await,
                Err(RuntimeError::Denied)
            ));
        }
        let retired = service.runtime_open(request()).await?;
        assert_eq!(
            serde_json::to_value(retired)?,
            serde_json::json!({"deliveryRetired": true})
        );
        assert_eq!(directory.calls.load(Ordering::Relaxed), 0);
        let mut next = runtime_request(&local);
        next.metadata_target = Some("input".into());
        assert!(matches!(
            service.restore_delivery(&next).await?,
            delivery::Resolution::Ordinary
        ));
        Ok(())
    }

    #[tokio::test]
    async fn journal_requires_live_identity_and_rejects_unadmitted_or_substituted_raw()
    -> Result<()> {
        use crate::application::ports::upload_journal::fixture::Journal;
        use crate::domain::upload::{Session, State};
        let directory = Arc::new(IdentityProbe::default());
        let (service, _, _) = runtime_fixture(Arc::clone(&directory))?;
        let journal: Arc<dyn UploadJournal> = Arc::new(Journal::default());
        let service = service.with_ingress_journal(Arc::clone(&journal));
        let locator = Uuid::new_v4().simple().to_string();
        let mut session = Session::fixture();
        session.tenant = TENANT.into();
        session.owner = "reader".into();
        session.object = "tenant_a/input".into();
        session.object_etag = "version".into();
        session.route.pipeline_id = PIPELINE.into();
        session.route.revision_id = REVISION.into();
        session.route.block_id = BLOCK.into();
        session.route.symbol_key = "input".into();
        session.state = State::Promoting;
        session.admission_hash = Sha256::digest(b"marker").to_vec();
        session.delivery_hash = Sha256::digest(locator.as_bytes()).to_vec();
        let facts = QueryContext {
            role: Some("reviewer".into()),
            region: Some("west".into()),
            mfa_verified: true,
            hour_utc: -1,
            ..Default::default()
        };
        session.context_hash =
            crate::application::ports::upload_policy::context_hash(&facts)?;
        journal.reserve(&session, &facts).await?;
        let mut metadata = std::collections::HashMap::from([
            ("owner".into(), session.owner.clone()),
            ("authz-gol-admission".into(), "marker".into()),
            ("ingestion-sha256".into(), session.file.digest_hex()?),
        ]);
        assert!(
            service
                .verify_journal_source(
                    TENANT,
                    &session.object,
                    "version",
                    &metadata
                )
                .await
                .is_err()
        );
        session.state = State::Published;
        journal.save(&mut session).await?;
        let (_, restored) = service
            .verify_journal_source(
                TENANT,
                &session.object,
                "version",
                &metadata,
            )
            .await?;
        assert_eq!(restored.role, facts.role);
        assert_eq!(restored.region, facts.region);
        assert!(!restored.mfa_verified);
        assert!((0..24).contains(&restored.hour_utc));
        let original = std::mem::take(&mut session.context_hash);
        journal.save(&mut session).await?;
        assert!(
            service
                .verify_journal_source(
                    TENANT,
                    &session.object,
                    "version",
                    &metadata
                )
                .await
                .is_err()
        );
        let mut tampered = runtime_request(&locator);
        tampered.metadata_target = Some("input".into());
        assert!(matches!(
            service.runtime_open(tampered).await,
            Err(RuntimeError::Denied)
        ));
        session.context_hash = original;
        journal.save(&mut session).await?;
        metadata.insert("ingestion-sha256".into(), "0".repeat(64));
        assert!(
            service
                .verify_journal_source(
                    TENANT,
                    &session.object,
                    "version",
                    &metadata
                )
                .await
                .is_err()
        );
        let mut request = runtime_request(&locator);
        request.metadata_target = Some("input".into());
        let reply = service.runtime_open(request).await?;
        assert_eq!(
            serde_json::to_value(reply)?,
            serde_json::json!({"deliveryRetired":true})
        );
        assert_eq!(directory.calls.load(Ordering::Relaxed), 1);
        Ok(())
    }

    fn prepared_checkpoint(
        worker: &Worker,
        proof: &str,
    ) -> Result<ResumedWorker> {
        let actor = &worker.admission.actor;
        let input = &worker.admission.input;
        let original = worker
            .resume
            .as_ref()
            .context("fixture resume unavailable")?;
        Ok(ResumedWorker {
            authority: ResumeAuthority {
                actor: Actor {
                    issuer: actor.issuer.clone(),
                    tenant: actor.tenant.clone(),
                    subject_type: actor.subject_type.clone(),
                    subject_id: actor.subject_id.clone(),
                    cedar: actor.cedar.clone(),
                    clearance: actor.clearance.clone(),
                },
                input: VerifiedInput {
                    source_object_id: input.source_object_id.clone(),
                    revision: input.revision.clone(),
                    flow: input.flow.clone(),
                },
                facts: worker.facts.clone(),
            },
            scope: ResumedScope {
                key: [2; 32],
                command_id: original.command_id,
                proof_hash: original.proof_hash,
                exact_handoff: true,
                producer: None,
                pipeline: original.pipeline.clone(),
                revision: original.revision.clone(),
                block: original.block.clone(),
            },
            dependencies: BTreeSet::new(),
            pins: BTreeMap::new(),
            source_marker: worker.source_marker,
            sealed: Some(SealedStage {
                result_hash: [9; 32],
                transfer_target: "fixture::Source".into(),
                checkpoint: proof.into(),
            }),
        })
    }

    #[tokio::test]
    async fn native_running_freezes_the_worker_until_its_exact_context_is_sealed()
    -> Result<()> {
        let (_, _, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        assert!(worker.accepts_effect(true)?);
        assert!(worker.accepts_effect(false)?);
        let set_history = |state| -> Result<()> {
            *worker.effects.lock().map_err(|_| {
                anyhow::anyhow!("Fixture effects unavailable")
            })? = state;
            Ok(())
        };
        set_history(EffectHistory::Ordinary)?;
        assert!(!worker.accepts_effect(true)?);
        assert!(worker.accepts_effect(false)?);
        set_history(EffectHistory::NativeRunning {
            context_id: "running-context".into(),
            transfer_target: "fixture::Source".into(),
            authorization_hash: [3; 32],
        })?;
        assert!(!worker.accepts_effect(true)?);
        assert!(!worker.accepts_effect(false)?);
        assert!(
            worker.accepts_checkpoint("running-context", "fixture::Source")?
        );
        assert!(
            !worker.accepts_checkpoint("other-context", "fixture::Source")?
        );
        assert!(
            !worker.accepts_checkpoint("running-context", "fixture::Other")?
        );
        Ok(())
    }

    #[tokio::test]
    async fn native_reservation_requires_the_full_original_worker_window()
    -> Result<()> {
        let (_, _, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let window = Duration::from_secs(u64::from(NATIVE_PENDING_SECONDS));
        let last_allowed = worker
            .expires
            .checked_sub(window)
            .context("fixture clock underflow")?;
        assert!(worker.covers_native_pending_window(last_allowed));
        assert!(!worker.covers_native_pending_window(
            last_allowed + Duration::from_nanos(1)
        ));
        assert!(!worker.covers_native_pending_window(worker.expires));
        Ok(())
    }

    #[tokio::test]
    async fn native_completion_recovers_after_gateway_restart() -> Result<()> {
        use crate::application::ports::gol_native_settlements::NativePermitReservation;
        use crate::gol_native_settlement_test_fixture::NativeSettlementFixture;

        let fixture = NativeSettlementFixture::start().await?;
        let store = fixture.connect().await?;
        let (first, admission, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let first = first.with_native_settlements(Arc::clone(&store));
        let id = Uuid::new_v4();
        let permit = id.simple().to_string();
        let boundary = Arc::clone(&worker.gate).try_lock_owned()?;
        let request = |tenant: &str, generation: &str, succeeded: bool| {
            CompleteEffects {
                tenant_id: tenant.into(),
                pipeline_id: PIPELINE.into(),
                pipeline_revision_id: REVISION.into(),
                block_id: BLOCK.into(),
                source_object_id: SOURCE.into(),
                admission: admission.clone(),
                context_id: "native_context".into(),
                generation_id: generation.into(),
                completion: permit.clone(),
                succeeded,
            }
        };
        let hash = request(TENANT, "native_generation", true)
            .completion_hash()
            .context("missing completion hash")?;
        let command = Uuid::new_v4();
        let reservation = |request_hash| NativePermitReservation {
            tenant: TENANT,
            command,
            attempt: 0,
            command_proof_hash: [42; 32],
            request_hash,
            authorization: "confirmed-native-authorization",
        };
        assert!(store.reserve(reservation(hash)).await?);
        assert!(!store.reserve(reservation([1; 32])).await?);
        assert!(worker.gate.try_lock().is_err());
        let registered = first.workers.permits.begin_reserved_native(
            TENANT,
            "native_context",
            Arc::clone(&worker.invalid),
            boundary,
            id,
        )?;
        assert_eq!(registered, permit);
        assert!(worker.gate.try_lock().is_err());
        drop(worker);
        drop(first);
        drop(store);

        let (restarted, _, _) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let store = fixture.connect().await?;
        let restarted = restarted.with_native_settlements(Arc::clone(&store));
        for (tenant, generation) in [
            ("foreign", "native_generation"),
            (TENANT, "foreign_generation"),
        ] {
            assert!(matches!(
                restarted
                    .runtime_effect(
                        EffectRequest::Complete(request(
                            tenant, generation, true
                        ),),
                        EffectAuthority::Worker
                    )
                    .await,
                Err(RuntimeError::Denied)
            ));
        }
        let complete = || {
            restarted.runtime_effect(
                EffectRequest::Complete(request(
                    TENANT,
                    "native_generation",
                    true,
                )),
                EffectAuthority::Worker,
            )
        };
        let (confirmed, duplicate) = tokio::join!(complete(), complete());
        let confirmed = confirmed?;
        assert_eq!(
            confirmed.native_authorization.as_deref(),
            Some("confirmed-native-authorization")
        );
        assert_eq!(
            confirmed.native_authorization,
            duplicate?.native_authorization
        );
        drop(restarted);
        let (restarted, _, _) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let restarted = restarted.with_native_settlements(Arc::clone(&store));
        assert!(matches!(
            restarted
                .runtime_effect(
                    EffectRequest::Complete(request(
                        TENANT,
                        "native_generation",
                        false
                    ),),
                    EffectAuthority::Worker
                )
                .await,
            Err(RuntimeError::Denied)
        ));
        let replayed = restarted
            .runtime_effect(
                EffectRequest::Complete(request(
                    TENANT,
                    "native_generation",
                    true,
                )),
                EffectAuthority::Worker,
            )
            .await?;
        assert_eq!(
            replayed.native_authorization,
            confirmed.native_authorization
        );
        assert!(!store.reserve(reservation([1; 32])).await?);

        fixture.expire(TENANT, hash).await?;
        assert!(matches!(
            restarted
                .runtime_effect(
                    EffectRequest::Complete(request(
                        TENANT,
                        "native_generation",
                        true
                    )),
                    EffectAuthority::Worker
                )
                .await,
            Err(RuntimeError::Denied)
        ));
        assert!(!store.reserve(reservation([1; 32])).await?);

        Ok(())
    }

    #[tokio::test]
    async fn native_recovery_seals_only_the_matching_settled_live_owner()
    -> Result<()> {
        use super::super::receipts::{
            CommandHandoff, StageCheckpointBinding, StageCheckpointEvidence,
        };
        use super::native_authorization::NativeOwnerSeal;

        let (service, _, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let origin = LineageOrigin {
            issuer: worker.admission.actor.issuer.to_string(),
            subject_id: worker.admission.actor.subject_id.to_string(),
            source_object_id: SOURCE.into(),
            source_revision: worker.admission.input.revision.to_string(),
            source_marker: worker.source_marker,
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: REVISION.into(),
            producer_block: None,
            pins: BTreeMap::new(),
            handoff: None,
        };
        let command = CommandHandoff {
            block_id: BLOCK.into(),
            command_id: Uuid::from_u128(42),
            input_digest: None,
        };
        let evidence = StageCheckpointEvidence {
            origin: &origin,
            flow: &Flow::new(Classification::Restricted),
            dependencies: &BTreeSet::new(),
        };
        let seal = NativeOwnerSeal {
            binding: StageCheckpointBinding {
                tenant: TENANT,
                source: SOURCE,
                pipeline: PIPELINE,
                revision: REVISION,
                command: &command,
                command_proof_hash: [1; 32],
                result_hash: [6; 32],
                transfer_target: "fixture::Source",
            },
            authorization_hash: [3; 32],
            evidence,
        };
        let issue = |_: &Flow| Ok("signed-checkpoint".to_owned());
        let now = Instant::now();
        assert!(service.seal_live_native_owner(&seal, now, issue).is_err());
        *worker
            .effects
            .lock()
            .map_err(|_| anyhow::anyhow!("Fixture effects unavailable"))? =
            EffectHistory::NativeRunning {
                context_id: "running-context".into(),
                transfer_target: "fixture::Source".into(),
                authorization_hash: [7; 32],
            };
        assert!(service.seal_live_native_owner(&seal, now, issue).is_err());
        *worker
            .effects
            .lock()
            .map_err(|_| anyhow::anyhow!("Fixture effects unavailable"))? =
            EffectHistory::NativeRunning {
                context_id: "running-context".into(),
                transfer_target: "fixture::Source".into(),
                authorization_hash: [3; 32],
            };
        let (_, other_token, other_owner) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        {
            let mut entries =
                service.workers.entries.lock().map_err(|_| {
                    anyhow::anyhow!("Fixture workers unavailable")
                })?;
            entries.insert(other_token.clone(), other_owner);
        }
        assert!(service.seal_live_native_owner(&seal, now, issue).is_err());
        {
            let mut entries =
                service.workers.entries.lock().map_err(|_| {
                    anyhow::anyhow!("Fixture workers unavailable")
                })?;
            assert!(entries.remove(&other_token).is_some());
        }
        worker.invalid.store(true, Ordering::Release);
        assert!(service.seal_live_native_owner(&seal, now, issue).is_err());
        worker.invalid.store(false, Ordering::Release);
        let pending = worker.gate.lock().await;
        assert!(service.seal_live_native_owner(&seal, now, issue).is_err());
        assert!(
            service
                .seal_live_native_owner(&seal, worker.expires, issue)
                .is_err()
        );
        drop(pending);

        assert_eq!(
            service.seal_live_native_owner(&seal, now, issue)?,
            "signed-checkpoint"
        );
        assert_eq!(
            worker.admission.context.current_label()?.classification,
            Classification::Restricted
        );
        assert_eq!(
            service.seal_live_native_owner(
                &seal,
                now,
                |_| Ok("new".into())
            )?,
            "signed-checkpoint"
        );
        assert_eq!(
            service.seal_live_native_owner(&seal, worker.expires, |_| Ok(
                "without-expired-owner".into()
            ))?,
            "without-expired-owner"
        );
        Ok(())
    }

    #[tokio::test]
    async fn only_a_valid_clock_change_can_reuse_background_facts()
    -> Result<()> {
        let (_, _, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        for hour in 0..24 {
            let current = QueryContext {
                hour_utc: hour,
                ..worker.facts.clone()
            };
            assert!(worker.matches_background(&current));
            assert_eq!(worker.facts_at(hour).as_ref(), &current);
            for changed in [
                QueryContext {
                    mfa_verified: true,
                    ..current.clone()
                },
                QueryContext {
                    region: Some("new".into()),
                    ..current.clone()
                },
                QueryContext {
                    role: Some("other".into()),
                    ..current.clone()
                },
                QueryContext {
                    request_id: "new".into(),
                    ..current.clone()
                },
                QueryContext {
                    trace_id: Some("other".into()),
                    ..current.clone()
                },
                QueryContext {
                    internal_device: true,
                    ..current.clone()
                },
                QueryContext {
                    hour_utc: 24,
                    ..current.clone()
                },
                QueryContext {
                    hour_utc: -1,
                    ..current.clone()
                },
            ] {
                assert!(!worker.matches_background(&changed));
            }
        }
        Ok(())
    }

    #[tokio::test]
    async fn utc_rollover_keeps_one_calculation_and_its_observed_flow()
    -> Result<()> {
        let (_, token, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let mut entries =
            BTreeMap::from([(token.clone(), Arc::clone(&worker))]);
        let mut pending =
            prepared_checkpoint(&worker, "signed-exact-checkpoint")?;
        pending.sealed = None;
        pending.scope.key =
            worker.resume.as_ref().context("missing scope")?.key;
        let observed = Flow::new(Classification::Restricted);
        worker.admission.context.include_input(&observed)?;
        let now = Instant::now();
        pending.authority.facts.hour_utc = 1;
        assert_eq!(
            checkpoint::current_admission(&mut entries, &pending, now)?,
            Some(token)
        );
        assert_eq!(worker.admission.context.current_label()?, observed);
        assert!(!worker.invalid.load(Ordering::Acquire));
        pending.authority.facts.region = Some("different".into());
        assert_eq!(
            checkpoint::current_admission(&mut entries, &pending, now)?,
            None
        );
        assert!(worker.invalid.load(Ordering::Acquire));
        Ok(())
    }

    #[tokio::test]
    async fn checkpoint_restore_keeps_one_exact_owner_until_its_effect_settles()
    -> Result<()> {
        let (_, token, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let mut entries =
            BTreeMap::from([(token.clone(), Arc::clone(&worker))]);
        let restore = prepared_checkpoint(&worker, "signed-exact-checkpoint")?;
        let different =
            prepared_checkpoint(&worker, "signed-other-checkpoint")?;
        let now = Instant::now();

        assert!(
            checkpoint::current_admission(&mut entries, &restore, now)
                .is_err()
        );
        *worker.sealed.lock().map_err(|_| {
            anyhow::anyhow!("fixture checkpoint unavailable")
        })? = prepared_checkpoint(&worker, "signed-exact-checkpoint")?.sealed;
        assert!(
            checkpoint::current_admission(&mut entries, &different, now)
                .is_err()
        );
        assert_eq!(
            checkpoint::current_admission(&mut entries, &restore, now)?,
            Some(token.clone())
        );

        let (_, other_token, other_worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let mut stale =
            prepared_checkpoint(&other_worker, "signed-exact-checkpoint")?;
        *other_worker.sealed.lock().map_err(|_| {
            anyhow::anyhow!("fixture checkpoint unavailable")
        })? = prepared_checkpoint(&other_worker, "signed-exact-checkpoint")?
            .sealed;
        stale.authority.facts.region = Some("other".into());
        let mut isolated = BTreeMap::from([(other_token, other_worker)]);
        assert_eq!(
            checkpoint::current_admission(&mut isolated, &stale, now)?,
            None
        );
        assert!(isolated.is_empty());

        let active = worker.gate.lock().await;
        assert!(
            checkpoint::current_admission(&mut entries, &restore, now)
                .is_err()
        );

        worker.invalid.store(true, Ordering::Release);
        let expired = worker.expires + Duration::from_secs(1);
        assert!(checkpoint::worker_is_retained(&worker, expired));
        assert!(
            checkpoint::current_admission(&mut entries, &restore, now)
                .is_err()
        );
        assert!(entries.contains_key(&token));

        drop(active);
        assert!(!checkpoint::worker_is_retained(&worker, expired));
        assert_eq!(
            checkpoint::current_admission(&mut entries, &restore, now)?,
            None
        );
        assert!(entries.is_empty());

        Ok(())
    }

    #[tokio::test]
    async fn analytic_reads_cannot_borrow_a_worker_admission() -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        let (service, token, _) = runtime_fixture(Arc::clone(&directory))?;
        let mut source = serde_json::json!({"kind":"events","ids":["event"],"start_ms":0,"end_ms":8,"fields":["a"],"admission":token});
        for expected in [0, 1] {
            let result = service
                .analytical_rows(
                    (TENANT, "reader"),
                    &QueryContext::default(),
                    &source,
                )
                .await;
            assert!(result.is_err());
            assert_eq!(directory.calls.load(Ordering::Relaxed), expected);
            source
                .as_object_mut()
                .context("Source")?
                .remove("admission");
        }
        Ok(())
    }

    #[tokio::test]
    async fn invalid_stage_cannot_issue_checkpoint_before_authority_checks()
    -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        let (service, admission, worker) =
            runtime_fixture(Arc::clone(&directory))?;
        worker.invalid.store(true, Ordering::Release);
        let request = serde_json::from_value(serde_json::json!({
            "checkpointAction":"issue",
            "tenantId":TENANT, "pipelineId":PIPELINE,
            "pipelineRevisionId":REVISION, "blockId":BLOCK,
            "sourceObjectId":SOURCE, "commandId":Uuid::from_u128(42),
            "admission":admission, "contextId":"fixture_context",
            "resultHash":vec![9;32], "transferTarget":"fixture::Source"
        }))?;

        assert!(matches!(
            service.runtime_checkpoint(request).await,
            Err(RuntimeError::Denied)
        ));
        assert_eq!(directory.calls.load(Ordering::Relaxed), 0);
        Ok(())
    }

    #[tokio::test]
    async fn runtime_open_rejects_foreign_or_rescoped_admissions_before_identity_checks()
    -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        let (service, token, _) = runtime_fixture(Arc::clone(&directory))?;

        let foreign = RuntimeRequest {
            tenant_id: "tenant_b".into(),
            source_object_id: "raw:tenant_b/input".into(),
            ..runtime_request(&token)
        };
        let wrong_source = RuntimeRequest {
            source_object_id: "raw:tenant_a/other".into(),
            ..runtime_request(&token)
        };
        let wrong_block = RuntimeRequest {
            block_id: "another_block".into(),
            ..runtime_request(&token)
        };
        for request in [foreign, wrong_source, wrong_block] {
            assert!(matches!(
                service.runtime_open(request).await,
                Err(RuntimeError::Denied)
            ));
        }
        assert_eq!(directory.calls.load(Ordering::Relaxed), 0);

        assert!(matches!(
            service.runtime_open(runtime_request(&token)).await,
            Err(RuntimeError::Denied)
        ));
        assert_eq!(directory.calls.load(Ordering::Relaxed), 1);
        Ok(())
    }

    #[tokio::test]
    async fn cancelling_an_open_before_authority_completes_releases_the_boundary()
    -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        directory.suspended.store(true, Ordering::Relaxed);
        let (service, token, worker) =
            runtime_fixture(Arc::clone(&directory))?;

        let mut opening =
            Box::pin(service.runtime_open(runtime_request(&token)));
        assert!(matches!(futures::poll!(opening.as_mut()), Poll::Pending));
        assert_eq!(directory.calls.load(Ordering::Relaxed), 1);
        assert!(worker.gate.try_lock().is_err());

        drop(opening);

        assert!(worker.gate.try_lock().is_ok());
        assert!(!worker.invalid.load(Ordering::Acquire));
        assert!(
            worker
                .leases
                .lock()
                .map_err(|_| anyhow::anyhow!("Fixture leases poisoned"))?
                .is_empty()
        );
        Ok(())
    }

    #[tokio::test]
    async fn resumed_worker_cannot_attest_input_even_with_the_ingress_authority()
    -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        let (service, token, _) = runtime_fixture(Arc::clone(&directory))?;
        let effect = serde_json::from_value(serde_json::json!({
            "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": REVISION,
            "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": token,
            "contextId": "fixture_context", "generationId": "fixture_generation",
            "effects": [{
                "operation":"transfer", "target":"fixture::Source",
                "destination":"kafka", "purpose":"pipeline_dispatch",
                "handoff":{
                    "blockId":BLOCK, "commandId":Uuid::from_u128(42),
                    "inputDigest":{"version":1,"sha256":"aa".repeat(32)}
                }
            }]
        }))?;
        assert!(matches!(
            service
                .runtime_effect(effect, EffectAuthority::BrokerIssuer)
                .await,
            Err(RuntimeError::Denied)
        ));
        assert_eq!(directory.calls.load(Ordering::Relaxed), 0);

        Ok(())
    }

    #[tokio::test]
    async fn sealed_worker_rejects_foreign_projection_and_effect_under_the_gate()
    -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        let (service, token, worker) =
            runtime_fixture(Arc::clone(&directory))?;
        *worker
            .sealed
            .lock()
            .map_err(|_| anyhow::anyhow!("Fixture checkpoint poisoned"))? =
            Some(SealedStage {
                result_hash: [9; 32],
                transfer_target: "fixture::Source".into(),
                checkpoint: "checkpoint".into(),
            });

        let mut projection = runtime_request(&token);
        projection.metadata_target = Some("fixture::Other".into());
        let mut phase = "entry";
        assert!(service.open_worker(projection, &mut phase).await.is_err());
        assert_eq!(phase, "boundary");
        assert!(worker.gate.try_lock().is_ok());

        let effect = serde_json::from_value(serde_json::json!({
            "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": REVISION,
            "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": token,
            "contextId": "fixture_context", "generationId": "fixture_generation",
            "effects": [{
                "operation":"transfer", "target":"fixture::Other",
                "destination":"kafka", "purpose":"pipeline_dispatch"
            }]
        }))?;
        assert!(service.begin_effects(effect, &mut phase).await.is_err());
        assert_eq!(phase, "effect_ownership");
        assert!(worker.gate.try_lock().is_ok());
        assert_eq!(directory.calls.load(Ordering::Relaxed), 0);
        Ok(())
    }

    #[tokio::test]
    async fn runtime_effect_replay_stays_closed_after_calculation_invalidation()
    -> Result<()> {
        let directory = Arc::new(IdentityProbe::default());
        let (service, token, worker) =
            runtime_fixture(Arc::clone(&directory))?;
        worker.invalid.store(true, Ordering::Release);
        for _ in 0..2 {
            let request = serde_json::from_value(serde_json::json!({
                "tenantId": TENANT,
                "pipelineId": PIPELINE,
                "pipelineRevisionId": REVISION,
                "blockId": BLOCK,
                "sourceObjectId": SOURCE,
                "admission": token,
                "contextId": "fixture_context",
                "generationId": "fixture_generation",
                "effects": [{
                    "operation": "transfer",
                    "target": "fixture::Source",
                    "destination": "fixture_destination",
                    "purpose": "fixture_purpose"
                }]
            }))?;

            assert!(matches!(
                service
                    .runtime_effect(request, EffectAuthority::Worker)
                    .await,
                Err(RuntimeError::Denied)
            ));
        }
        assert_eq!(directory.calls.load(Ordering::Relaxed), 0);
        assert!(worker.gate.try_lock().is_ok());
        Ok(())
    }

    #[test]
    fn denied_candidate_cannot_seed_a_later_read_at_the_same_label()
    -> Result<()> {
        let input = Dependency {
            ontology: "fixture.lineage".into(),
            target: "A".into(),
            instance_id: "input".into(),
            revision: "original".into(),
            operation: Operation::Read,
        };
        // A passed, then Z failed before A's prerequisite B was retained.
        let mut rechecked = BTreeSet::from([input.clone()]);
        assert!(!candidate_allowed::<()>(
            Err(RuntimeError::Denied.into()),
            "receipt_dependencies",
            &mut rechecked,
        )?);
        assert!(!rechecked.contains(&input));
        let guard = Dependency {
            target: "B".into(),
            ..input.clone()
        };
        rechecked.extend([input.clone(), guard.clone()]);
        assert!(candidate_allowed(Ok(()), "active_policy", &mut rechecked)?);
        assert!(rechecked.contains(&input) && rechecked.contains(&guard));
        assert!(
            candidate_allowed::<()>(
                Err(RuntimeError::Unavailable.into()),
                "receipt_dependencies",
                &mut rechecked,
            )
            .is_err()
        );
        Ok(())
    }

    #[test]
    fn revalidation_retains_an_indirect_read_after_a_third_publication()
    -> Result<()> {
        use galadril_ontology::{ModuleVersion, Version};
        let module = ModuleVersion::new(
            "fixture.lineage".parse()?,
            Version::new(1, 0, 0),
        );
        let root =
            Route::new(module.reference("Root".parse()?), Operation::Read);
        let guard =
            Route::new(module.reference("Guard".parse()?), Operation::Read);
        let old = Dependency {
            ontology: "fixture.lineage".into(),
            target: reference_key(&root.target),
            instance_id: "input".into(),
            revision: "original".into(),
            operation: Operation::Read,
        };
        let mut history = BTreeSet::from([old.clone()]);
        for required in [vec![&root, &guard], vec![&root]] {
            history.extend(revalidated_reads(&old, required));
        }
        assert_eq!(history.len(), 2);
        assert!(history.contains(&Dependency {
            target: reference_key(&guard.target),
            ..old
        }));
        Ok(())
    }

    #[test]
    fn retained_reads_union_both_contracts_at_the_actual_input_revision()
    -> Result<()> {
        use galadril_ontology::{ModuleVersion, Version};
        let module = ModuleVersion::new(
            "fixture.lineage".parse()?,
            Version::new(1, 0, 0),
        );
        let old =
            Route::new(module.reference("Old".parse()?), Operation::Read);
        let new =
            Route::new(module.reference("New".parse()?), Operation::Read);
        let output =
            Route::new(module.reference("New".parse()?), Operation::Write);
        let mut observed = BTreeSet::new();
        for routes in [[&old, &output], [&old, &new]] {
            retain_reads(
                &mut observed,
                "fixture.lineage",
                "page",
                "attachment_etag",
                routes,
            );
        }
        assert_eq!(observed.len(), 2);
        for route in [old, new] {
            assert!(observed.contains(&Dependency {
                ontology: "fixture.lineage".into(),
                target: reference_key(&route.target),
                instance_id: "page".into(),
                revision: "attachment_etag".into(),
                operation: Operation::Read,
            }));
        }
        Ok(())
    }

    #[test]
    fn approved_roots_issue_verifiable_value_and_handoff_attestations()
    -> Result<()> {
        check_attestations(BTreeSet::new())
    }

    #[tokio::test]
    async fn capacity_refusal_invalidates_without_growing_history()
    -> Result<()> {
        let (_, _, worker) =
            runtime_fixture(Arc::new(IdentityProbe::default()))?;
        let input = |row| Dependency {
            ontology: "fixture.lineage".into(),
            target: "fixture.lineage::Record".into(),
            instance_id: format!("input_{row}"),
            revision: "etag".into(),
            operation: Operation::Read,
        };
        let full = (0..4096).map(input).collect::<BTreeSet<_>>();
        drop(worker.retain_dependencies(full.clone())?);
        drop(worker.retain_dependencies(full.clone())?);
        for row in 4096..4100 {
            assert!(
                worker
                    .retain_dependencies(BTreeSet::from([input(row)]))
                    .is_err()
            );
            assert!(worker.invalid.load(Ordering::Acquire));
            let history = worker
                .dependencies
                .lock()
                .map_err(|_| anyhow::anyhow!("Unavailable history"))?;
            assert!(*history == full);
        }
        assert!(worker.retain_dependencies(BTreeSet::new()).is_err());
        Ok(())
    }

    #[test]
    fn large_study_preserves_each_write_and_handoff_input() -> Result<()> {
        let mut history = BTreeSet::new();
        for row in 0..96 {
            for field in 0..(60 + row % 3) {
                history.insert(Dependency {
                    ontology: "fixture.lineage".into(),
                    target: format!("fixture.lineage::Record.field_{field}"),
                    instance_id: format!("input_{row}"),
                    revision: format!("etag_{row}"),
                    operation: Operation::Read,
                });
            }
        }
        assert_eq!(history.len(), 5856);
        check_attestations(history)
    }

    fn check_attestations(mut retained: BTreeSet<Dependency>) -> Result<()> {
        use galadril_ontology::{ModuleVersion, Version};
        use serde_json::json;

        let signer = ReceiptSigner::new(&[17; 32])?;
        let target: Reference = ModuleVersion::new(
            "fixture.lineage".parse()?,
            Version::new(1, 0, 0),
        )
        .reference("Record".parse()?)
        .into();
        let checked_root = |id: &str, operation| -> Result<Access> {
            Ok(Access {
                route: Route::new(target.clone(), operation),
                instance: Instance {
                    tenant: TENANT.into(),
                    owner: owner(&target)?.clone(),
                    id: id.into(),
                },
                destination: "kafka".parse()?,
                purpose: "pipeline_dispatch".parse()?,
            })
        };
        let checked = [
            checked_root("source", Operation::Read)?,
            checked_root("write_observation", Operation::Read)?,
            checked_root("stored", Operation::Write)?,
            checked_root("handoff", Operation::Transfer)?,
        ];
        let proposal = json!({"value": "accepted"});
        let command = Uuid::from_u128(42);
        let effects: Vec<RequestedEffect> = serde_json::from_value(json!([{
            "operation": "read", "target": "fixture.lineage::Record",
            "destination": "kafka", "purpose": "pipeline_dispatch",
            "instanceId": "source",
        }, {
            "operation": "write", "target": "fixture.lineage::Record",
            "destination": "kafka", "purpose": "pipeline_dispatch",
            "instanceId": "stored", "proposal": proposal,
        }, {
            "operation": "transfer", "target": "fixture.lineage::Record",
            "destination": "kafka", "purpose": "pipeline_dispatch",
            "handoff": { "blockId": BLOCK, "commandId": command },
        }]))?;
        let origin = LineageOrigin {
            issuer: "fixture_issuer".into(),
            subject_id: "reader".into(),
            source_object_id: SOURCE.into(),
            source_revision: "fixture_etag".into(),
            source_marker: [53; 32],
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: REVISION.into(),
            producer_block: None,
            pins: BTreeMap::new(),
            handoff: None,
        };
        retained.insert(Dependency {
            ontology: "fixture.lineage".into(),
            target: reference_key(&target),
            instance_id: "source".into(),
            revision: "fixture_etag".into(),
            operation: Operation::Read,
        });
        let flow = Flow::new(Classification::Restricted);

        let receipts = issue_effect_receipts(
            Some(&signer),
            &effects,
            &checked,
            vec![0, 2, 3],
            EffectAttestation {
                tenant: TENANT,
                generation: "abcdef0123456789abcdef0123456789",
                source_revision: "0123456789abcdef0123456789abcdef",
                flow: &flow,
                dependencies: &retained,
                lineage: &origin,
            },
        )?;

        let [None, Some(write), Some(handoff)] = receipts.as_slice() else {
            anyhow::bail!("Expected ordered write and handoff receipts");
        };
        let value = signer.verify(write, TENANT, "stored", &proposal)?;
        assert!(value.dependencies == retained);
        let generic = signer
            .verify_lineage(write, TENANT, SOURCE, PIPELINE, REVISION)?;
        assert!(
            verify_resume_command(&generic, BLOCK, command, false).is_ok()
        );
        assert!(
            verify_resume_command(&generic, BLOCK, command, true).is_err()
        );
        assert!(value.flow == flow);
        let command_receipt = signer
            .verify_lineage(handoff, TENANT, SOURCE, PIPELINE, REVISION)?;
        verify_resume_command(&command_receipt, BLOCK, command, true)?;
        assert!(
            verify_resume_command(
                &command_receipt,
                BLOCK,
                Uuid::from_u128(43),
                true
            )
            .is_err()
        );
        assert!(
            verify_resume_command(
                &command_receipt,
                "other-step",
                command,
                true
            )
            .is_err()
        );
        assert!(
            signer
                .verify_lineage(
                    handoff,
                    TENANT,
                    "raw:fixture/other",
                    PIPELINE,
                    REVISION
                )
                .is_err()
        );
        assert!(
            signer
                .verify_lineage(
                    handoff,
                    TENANT,
                    SOURCE,
                    PIPELINE,
                    "other-revision"
                )
                .is_err()
        );
        assert!(command_receipt.dependencies == retained);
        Ok(())
    }

    #[test]
    fn generation_conflict_keeps_previous_pin_set_intact() {
        let initial =
            BTreeMap::from([("retained".into(), "generation-a".into())]);
        let compatible = ("new".into(), "generation-b".into());
        let conflicting = ("retained".into(), "generation-c".into());

        for incoming in [
            [compatible.clone(), conflicting.clone()],
            [conflicting, compatible.clone()],
        ] {
            let mut pins = initial.clone();
            assert!(record_generation_pins(&mut pins, incoming).is_err());
            assert_eq!(pins, initial);
        }

        let mut pins = initial.clone();
        let other_generation = ("new".into(), "generation-c".into());
        assert!(
            record_generation_pins(&mut pins, [compatible, other_generation])
                .is_err()
        );
        assert_eq!(pins, initial);
    }

    #[test]
    fn compatible_generation_pins_are_idempotent() -> Result<()> {
        let retained = ("retained".into(), "generation-a".into());
        let added = ("new".into(), "generation-b".into());
        let mut pins = BTreeMap::from([retained.clone()]);

        record_generation_pins(
            &mut pins,
            [retained.clone(), added.clone(), added.clone()],
        )?;
        record_generation_pins(&mut pins, [retained.clone(), added.clone()])?;

        assert_eq!(pins, BTreeMap::from([retained, added]));
        Ok(())
    }

    #[test]
    fn handoff_issuer_channel_rejects_the_ordinary_worker_key() {
        let issuer =
            ring::hmac::Key::new(ring::hmac::HMAC_SHA256, &[0x5b; 32]);
        let domain = b"galadril.gol.handoff-issuer.v1";
        assert!(verify_channel_key(&issuer, &"5b".repeat(32), domain));
        assert!(!verify_channel_key(&issuer, &"17".repeat(32), domain));
    }

    #[test]
    fn scribe_attachment_receiver_key_must_be_disjoint_from_other_gol_keys()
    -> Result<()> {
        use super::super::{select_scribe_attachment_key, to_channel_key};

        let worker = [1; 32];
        let signer = [2; 32];
        let issuer = to_channel_key(&[3; 32]);
        for shared in [worker, signer, [3; 32]] {
            assert!(
                select_scribe_attachment_key(
                    &shared,
                    Some(&worker),
                    Some(&signer),
                    Some(&issuer)
                )
                .is_err()
            );
        }
        assert!(
            select_scribe_attachment_key(
                &[4; 32],
                None,
                Some(&signer),
                Some(&issuer)
            )
            .is_err()
        );
        let receiver = select_scribe_attachment_key(
            &[4; 32],
            Some(&worker),
            Some(&signer),
            Some(&issuer),
        )?;
        let domain = b"galadril.gol.scribe-attachment-receiver.v1";
        assert!(verify_channel_key(&receiver, &"04".repeat(32), domain));
        assert!(!verify_channel_key(&receiver, &"01".repeat(32), domain));
        Ok(())
    }

    #[test]
    fn worker_key_decoder_requires_exact_hexadecimal_width() {
        assert_eq!(parse_worker_key(&"aF".repeat(32)), Some([0xaf; 32]));
        assert_eq!(parse_worker_key(&"af".repeat(31)), None);
        assert_eq!(parse_worker_key(&"ag".repeat(32)), None);
        assert_eq!(parse_worker_key(&"é".repeat(32)), None);
    }

    #[test]
    fn worker_json_representation_accepts_native_floats_and_exact_integers() {
        let options = worker_json_options();
        assert!(options.allow_float_rounding);
        assert_eq!(options.integers, IntegerEncoding::DecimalStrings);
        assert!(!ExportOptions::default().allow_float_rounding);
    }

    #[test]
    fn ingress_floor_requires_the_exact_tenant_and_group() {
        let public = Flow::new(Classification::Public);
        let restricted = Flow::new(Classification::Restricted);
        let floors = BTreeMap::from([
            ("tenant_a/default".into(), public.clone()),
            ("tenant_b/default".into(), restricted.clone()),
            ("default".into(), public.clone()),
        ]);

        assert_eq!(
            ingress_floor(&floors, "tenant_a", "default"),
            Some(&public)
        );
        assert_eq!(
            ingress_floor(&floors, "tenant_b", "default"),
            Some(&restricted)
        );
        assert!(ingress_floor(&floors, "tenant_c", "default").is_none());
        assert!(ingress_floor(&floors, "tenant_a", "other").is_none());
    }

    #[tokio::test]
    async fn worker_metadata_retries_an_expired_reader_once() -> Result<()> {
        let mut attempts = 0;
        let value = retry_worker_metadata(|| {
            attempts += 1;
            std::future::ready(match attempts {
                1 => Err(RemoteError::Expired.into()),
                2 => Ok("approved metadata"),
                _ => Err(anyhow::anyhow!("Unexpected reader retry")),
            })
        })
        .await?;
        assert_eq!(attempts, 2);
        assert_eq!(value, "approved metadata");
        Ok(())
    }

    #[tokio::test]
    async fn worker_metadata_rechecks_authorization_after_an_outage()
    -> Result<()> {
        let mut attempts = 0;
        let value = retry_worker_metadata(|| {
            attempts += 1;
            std::future::ready(match attempts {
                1 => Err(ExportError::AuthorizationUnavailable.into()),
                2 => Ok("approved metadata"),
                _ => Err(anyhow::anyhow!("Unexpected authority retry")),
            })
        })
        .await?;
        assert_eq!(attempts, 2);
        assert_eq!(value, "approved metadata");
        Ok(())
    }

    #[tokio::test]
    async fn worker_metadata_keeps_denials_and_persistent_expiry_closed() {
        let mut denied_attempts = 0;
        let denied = retry_worker_metadata(|| {
            denied_attempts += 1;
            std::future::ready(Err::<(), _>(RuntimeError::Denied.into()))
        })
        .await;
        assert_eq!(denied_attempts, 1);
        assert!(denied.is_err_and(|error| error.is::<RuntimeError>()));

        let mut expired_attempts = 0;
        let expired = retry_worker_metadata(|| {
            expired_attempts += 1;
            std::future::ready(Err::<(), _>(RemoteError::Expired.into()))
        })
        .await;
        assert_eq!(expired_attempts, 2);
        assert!(expired.is_err_and(|error| {
            error.downcast_ref::<RemoteError>() == Some(&RemoteError::Expired)
        }));
    }
}
