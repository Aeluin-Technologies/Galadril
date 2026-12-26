//! Vision dispatcher authorization and live broker release scopes.

use std::collections::BTreeSet;
use std::future::Future;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::time::{Instant, sleep_until, timeout_at};
use uuid::Uuid;

use crate::authorization::AuthorizationPort;
use crate::command_input::CommandInputDigest;
use crate::domain::artifact::PublicationDigest;
use crate::domain::transfer::{TransferSelector, valid_selector};
use crate::ledger::NativeAuthorization;

mod contract;
pub use contract::GolExecutionContract;
use contract::SymbolKind;

pub(crate) mod checkpoint;
use checkpoint::GolCheckpoint;
pub(crate) use checkpoint::{
    CheckpointCommand, NativeRecoveryRequest, VerifiedInputDigest,
};

#[cfg(test)]
#[path = "../../../tests/unit/gol/host.rs"]
mod tests;

const MAX_LINEAGE_BYTES: usize = 65_536;
const MAX_PERMIT_BYTES: usize = 4_096;
const NATIVE_COMPLETION_BUDGET: Duration = Duration::from_secs(12);
const NATIVE_COMPLETION_ATTEMPT: Duration = Duration::from_secs(2);
const NATIVE_COMPLETION_FIRST_BACKOFF: Duration = Duration::from_millis(100);
const NATIVE_COMPLETION_MAX_BACKOFF: Duration = Duration::from_secs(1);

/// A payload-free error at the GOL workload boundary.
#[derive(Clone, Copy, Debug, Eq, PartialEq, thiserror::Error)]
pub enum GolError {
    /// Locally invalid route, source, selector, or handle.
    #[error("invalid GOL request")]
    Invalid,
    /// Gateway refused the request or returned an unusable permission.
    #[error("GOL operation denied")]
    Denied,
    /// The authenticated host explicitly retired a journaled delivery.
    #[error("GOL delivery retired")]
    DeliveryRetired,
    /// Gateway could not be contacted or could not resolve the operation.
    #[error("GOL operation unavailable")]
    Unavailable,
}

/// A broker adapter's knowledge of whether a send could have taken effect.
pub trait BrokerDeliveryError {
    /// Returns true only when the send is known to have had no effect.
    fn is_confirmed_rejection(&self) -> bool;
}

/// A publication failure distinguishes broker delivery from GOL completion.
#[derive(Debug, thiserror::Error)]
pub enum GolPublishError<E> {
    /// A valid release scope could not be established. The broker was not
    /// called.
    #[error("GOL release authorization failed")]
    Authorization(GolError),
    /// The broker returned a failure while holding the permit.
    #[error("broker delivery failed")]
    Broker {
        /// The broker delivery error.
        error: E,
        /// A secondary error finalizing the failed permit.
        completion: Option<GolError>,
    },
    /// The broker confirmed delivery, but Gateway did not confirm completion.
    #[error("GOL completion failed after broker delivery")]
    Completion(GolError),
}

/// Immutable Registry scope and exact Gateway-bound source for one transfer.
pub struct GolTransferScope {
    projection: Option<PublicationDigest>,
    resource: Resource,
    target: TransferSelector,
}

impl GolTransferScope {
    /// Bind the SHA-256 of the entire immutable wire definition only when
    /// the decoded route requires a sealed v2 type contract. Broker fields
    /// and plugin output cannot choose this expectation.
    pub(crate) fn for_step(
        publication: &crate::publication::Publication,
        step: &crate::publication::StepRoute,
        storage_uri: &str,
        transfer_target: &str,
    ) -> Result<Self, GolError> {
        let identity = publication.identity();
        let mut scope = Self::new(
            identity.tenant_id(),
            identity.pipeline_id(),
            identity.revision_id(),
            step.id(),
            storage_uri,
            transfer_target,
        )?;
        if step
            .capability_binding()
            .is_some_and(|binding| binding.projection_version == 2)
        {
            scope.projection = Some(publication.definition_digest().clone());
        }
        Ok(scope)
    }

    /// Binds the canonical Registry pipeline, revision, block and transfer
    /// selector.
    ///
    /// The caller supplies identifiers and the selector from its admitted
    /// publication. The storage URI may come from the command. Its key
    /// spelling is retained because Gateway binds an exact opaque source.
    ///
    /// # Errors
    ///
    /// Rejects invalid identifiers, selectors, URI syntax and foreign sources.
    pub fn new(
        tenant: &str,
        pipeline: &str,
        revision: &str,
        block: &str,
        storage_uri: &str,
        transfer_target: &str,
    ) -> Result<Self, GolError> {
        if ![pipeline, revision, block]
            .iter()
            .all(|id| valid_bounded_text(id, 128))
        {
            return Err(GolError::Invalid);
        }

        Ok(Self {
            projection: None,
            resource: Resource {
                tenant_id: tenant.into(),
                pipeline_id: pipeline.into(),
                pipeline_revision_id: revision.into(),
                block_id: block.into(),
                source_object_id: source_object_id(storage_uri, tenant)?
                    .into(),
            },
            target: TransferSelector::parse(transfer_target)
                .map_err(|_| GolError::Invalid)?,
        })
    }
}

/// One of the two sources of an opaque Gateway admission.
#[derive(Clone, Copy)]
pub enum CommandAdmission<'a> {
    /// Admission conveyed by trusted ingestion.
    Admission(&'a str),
    /// Signed parent handoff bound to this command ID.
    Lineage {
        /// Opaque proof issued by Gateway.
        proof: &'a str,
        /// Exact command that the proof authorizes.
        command_id: Uuid,
    },
}

/// A command that passed Gateway's live check for ledger admission.
///
/// Every release opens a fresh scope and obtains a new permit.
pub struct AdmittedGolCommand {
    scope: GolTransferScope,
    admission: Admission,
    publish_only: bool,
}

impl AdmittedGolCommand {
    pub(crate) fn into_scope(self) -> GolTransferScope {
        self.scope
    }

    /// Borrows the admission for another trusted Gateway runtime consumer.
    ///
    /// The opaque value is excluded from logs and broker handoffs.
    #[must_use]
    pub fn admission(&self) -> &str {
        &self.admission.0
    }
}

/// A downstream handoff declared by an already resolved publication route.
pub struct GolHandoff<'a> {
    recipient: &'a GolTransferScope,
    command_id: Uuid,
    input_digest: Option<CommandInputDigest>,
}

impl<'a> GolHandoff<'a> {
    /// Identifies the immutable recipient and command for a signed handoff.
    #[must_use]
    pub fn new(recipient: &'a GolTransferScope, command_id: Uuid) -> Self {
        Self {
            recipient,
            command_id,
            input_digest: None,
        }
    }

    pub(crate) fn with_input_digest(
        mut self,
        input: CommandInputDigest,
    ) -> Self {
        self.input_digest = Some(input);
        self
    }

    fn bind(
        &self,
        parent: &GolTransferScope,
    ) -> Result<HandoffBody<'_>, GolError> {
        let recipient = &self.recipient.resource;
        let parent = &parent.resource;
        if self.command_id.is_nil() ||
            recipient.tenant_id != parent.tenant_id ||
            recipient.pipeline_id != parent.pipeline_id ||
            recipient.pipeline_revision_id != parent.pipeline_revision_id ||
            recipient.source_object_id != parent.source_object_id
        {
            return Err(GolError::Denied);
        }

        Ok(HandoffBody {
            block_id: &recipient.block_id,
            command_id: self.command_id,
            input_digest: self.input_digest,
        })
    }
}

/// An opaque, Gateway-signed provenance handoff for one exact command.
pub struct GolLineage(String);

impl GolLineage {
    /// Borrows the proof for serialization into the addressed Kafka command.
    #[must_use]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// Uses Gateway as the authority for live ledger admission and broker release.
pub struct GolPublicationGate<A> {
    gateway: A,
}

impl<A: AuthorizationPort> GolPublicationGate<A> {
    /// Owns the client for the authenticated private Gateway endpoint.
    #[must_use]
    pub fn new(gateway: A) -> Self {
        Self { gateway }
    }

    /// Authorizes the command's exact route before acquiring an execution
    /// claim.
    ///
    /// # Errors
    ///
    /// Rejects invalid credentials, scopes, projections, and a denied or
    /// unavailable Gateway. A signed handoff is resumed before the live check.
    pub async fn authorize_before_claim(
        &self,
        scope: GolTransferScope,
        input: CommandAdmission<'_>,
    ) -> Result<AdmittedGolCommand, GolError> {
        authorize(&self.gateway, scope, input).await
    }

    /// Verifies a timer proof whose signed handoff must name its exact
    /// command.
    ///
    /// # Errors
    ///
    /// Rejects generic lineage, stale or mismatched scope, and denial or
    /// unavailability from Gateway.
    pub(crate) async fn authorize_scheduled(
        &self,
        scope: GolTransferScope,
        proof: &str,
        command_id: Uuid,
    ) -> Result<AdmittedGolCommand, GolError> {
        let admission =
            resume(&self.gateway, &scope, proof, command_id, true).await?;
        authorize_admission(&self.gateway, scope, admission).await
    }

    pub(crate) fn has_handoff_issuer(&self) -> bool {
        self.gateway.has_handoff_issuer()
    }

    pub(crate) async fn authorize_lookup(
        &self,
        scope: &GolTransferScope,
        command: CheckpointCommand<'_>,
    ) -> Result<(), GolError> {
        checkpoint::lookup(&self.gateway, scope, command, None)
            .await
            .map(|_| ())
    }

    pub(crate) async fn authorize_native_lookup(
        &self,
        scope: &GolTransferScope,
        command: CheckpointCommand<'_>,
        input: CommandInputDigest,
    ) -> Result<Option<VerifiedInputDigest>, GolError> {
        checkpoint::lookup(&self.gateway, scope, command, Some(input)).await
    }

    pub(crate) async fn issue_checkpoint(
        &self,
        admitted: &AdmittedGolCommand,
        command: CheckpointCommand<'_>,
        result_hash: [u8; 32],
    ) -> Result<GolCheckpoint, GolError> {
        checkpoint::issue(&self.gateway, admitted, command, result_hash).await
    }

    pub(crate) async fn restore_checkpoint(
        &self,
        scope: GolTransferScope,
        command: CheckpointCommand<'_>,
        result_hash: [u8; 32],
        checkpoint: &str,
    ) -> Result<AdmittedGolCommand, GolError> {
        checkpoint::restore(
            &self.gateway,
            scope,
            command,
            result_hash,
            checkpoint,
        )
        .await
    }

    /// Checks the published GOL block requirements before worker dispatch.
    ///
    /// The worker must still bind the same admission when using Gateway
    /// effects. This projection conveys no permission to release data.
    ///
    /// # Errors
    ///
    /// Rejects missing or disallowed symbol projections and denied or
    /// unavailable Gateway requests.
    pub async fn authorize_execution(
        &self,
        command: &AdmittedGolCommand,
        contract: &GolExecutionContract,
    ) -> Result<(), GolError> {
        authorize_execution(&self.gateway, command, contract).await
    }

    /// Holds a fresh Gateway permit while the provided broker send settles.
    ///
    /// The owning task must supervise the operation through delivery and
    /// permit completion. Dropping this future leaves completion to the
    /// Gateway expiry boundary. An unconfirmed broker error also retains the
    /// hold. The broker must bound its delivery deadline by the host permit
    /// lifetime.
    ///
    /// # Errors
    ///
    /// Reports admission or permit denial before invoking the sender. Reports
    /// delivery and completion failures separately for durable replay.
    pub async fn publish<T, E: BrokerDeliveryError, SendFuture>(
        &self,
        command: &AdmittedGolCommand,
        handoff: Option<GolHandoff<'_>>,
        send: impl FnOnce(Option<GolLineage>) -> SendFuture,
    ) -> Result<T, GolPublishError<E>>
    where
        SendFuture: Future<Output = Result<T, E>>,
    {
        publish(&self.gateway, command, handoff, send).await
    }

    pub(crate) async fn publish_native_running<
        T,
        E: BrokerDeliveryError,
        SendFuture,
    >(
        &self,
        command: &AdmittedGolCommand,
        request: NativeRecoveryRequest<'_>,
        send: impl FnOnce() -> SendFuture,
    ) -> Result<NativeAuthorization, GolPublishError<E>>
    where
        SendFuture: Future<Output = Result<T, E>>,
    {
        let (_, authorization) = publish_scoped(
            &self.gateway,
            command,
            None,
            Some(request.running()),
            |_| send(),
        )
        .await?;
        authorization.ok_or(GolPublishError::Completion(GolError::Unavailable))
    }

    pub(crate) async fn seal_native(
        &self,
        scope: &GolTransferScope,
        request: NativeRecoveryRequest<'_>,
        result_hash: [u8; 32],
        authorization: &NativeAuthorization,
    ) -> Result<GolCheckpoint, GolError> {
        checkpoint::seal_native(
            &self.gateway,
            scope,
            request,
            result_hash,
            authorization,
        )
        .await
    }
}

fn valid_bounded_text(value: &str, max: usize) -> bool {
    !value.is_empty() &&
        value.len() <= max &&
        !value.chars().any(char::is_control)
}

fn valid_tenant(tenant: &str) -> bool {
    tenant.len() <= 128 &&
        tenant
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphanumeric) &&
        tenant.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() ||
                matches!(byte, b'_' | b'.' | b':' | b'-')
        })
}

/// Extracts an exact Gateway-bound raw key from a tenant-scoped S3 URI.
///
/// URI parsing checks authority syntax, and the original source spelling
/// supplies the key. Percent escapes and dot segments remain part of the key.
///
/// # Errors
///
/// Rejects invalid tenant IDs, malformed URIs, foreign keys and oversized
/// keys.
pub fn source_object_id(uri: &str, tenant: &str) -> Result<String, GolError> {
    let key = crate::domain::schedule::raw_source_key(uri)
        .map_err(|_| GolError::Invalid)?;
    if !valid_tenant(tenant) ||
        !key.strip_prefix(tenant)
            .is_some_and(|suffix| suffix.starts_with('/'))
    {
        return Err(GolError::Invalid);
    }

    Ok(format!("raw:{key}"))
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Resource {
    tenant_id: Box<str>,
    pipeline_id: Box<str>,
    pipeline_revision_id: Box<str>,
    block_id: Box<str>,
    source_object_id: Box<str>,
}

#[derive(Serialize)]
#[serde(transparent)]
struct Admission(Box<str>);

impl Admission {
    fn parse(value: &str) -> Result<Self, GolError> {
        if value.len() == 32 &&
            value.bytes().all(|byte| byte.is_ascii_hexdigit())
        {
            Ok(Self(value.into()))
        } else {
            Err(GolError::Invalid)
        }
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
/// Data for the OpenBody authorization operation.
pub struct OpenBody<'a> {
    #[serde(skip_serializing_if = "Option::is_none")]
    projection_publication_sha256: Option<&'a PublicationDigest>,
    #[serde(flatten)]
    resource: &'a Resource,
    admission: &'a Admission,
    #[serde(skip_serializing_if = "Option::is_none")]
    metadata_target: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
/// Data for the ResumeBody authorization operation.
pub struct ResumeBody<'a> {
    #[serde(flatten)]
    resource: &'a Resource,
    lineage: &'a str,
    command_id: Uuid,
    #[serde(skip_serializing_if = "Option::is_none")]
    require_exact_handoff: Option<bool>,
}

#[derive(Deserialize)]
/// Data for the ResumedAdmission authorization operation.
pub struct ResumedAdmission {
    admission: String,
}

/// Only an explicit journal decision can retire a delivery without a lease.
#[derive(Deserialize)]
pub struct Lease(LeaseStatus);

#[derive(Deserialize)]
#[serde(untagged)]
enum LeaseStatus {
    Granted(GrantedLease),
    Retired(RetiredDelivery),
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct RetiredDelivery {
    delivery_retired: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct GrantedLease {
    delivery_admission: Option<String>,
    tenant_id: String,
    context_id: String,
    generation_id: String,
    symbols: Vec<Symbol>,
}

#[derive(Deserialize)]
struct Symbol {
    key: String,
    kind: SymbolKind,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Calculation<'a> {
    #[serde(flatten)]
    resource: &'a Resource,
    admission: &'a Admission,
    context_id: &'a str,
    generation_id: &'a str,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct HandoffBody<'a> {
    block_id: &'a str,
    command_id: Uuid,
    #[serde(skip_serializing_if = "Option::is_none")]
    input_digest: Option<CommandInputDigest>,
}

#[derive(Serialize)]
struct Effect<'a> {
    operation: &'static str,
    target: &'a str,
    destination: &'static str,
    purpose: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    handoff: Option<HandoffBody<'a>>,
}

#[derive(Serialize)]
/// Data for the Begin authorization operation.
pub struct Begin<'a> {
    #[serde(flatten)]
    calculation: &'a Calculation<'a>,
    effects: [Effect<'a>; 1],
    #[serde(
        rename = "nativeRunning",
        skip_serializing_if = "Option::is_none"
    )]
    native_running: Option<checkpoint::NativeRunning<'a>>,
}

#[derive(Deserialize)]
/// Data for the PermitResponse authorization operation.
pub struct PermitResponse {
    allowed: bool,
    permit: Option<String>,
    receipts: Option<serde_json::Value>,
}

#[derive(Serialize)]
/// Data for the Finish authorization operation.
pub struct Finish<'a> {
    #[serde(flatten)]
    calculation: &'a Calculation<'a>,
    completion: &'a str,
    succeeded: bool,
}

#[derive(Deserialize)]
/// Data for the Completed authorization operation.
pub struct Completed {
    allowed: bool,
    #[serde(rename = "nativeAuthorization")]
    native_authorization: Option<String>,
}

async fn authorize(
    gateway: &impl AuthorizationPort,
    scope: GolTransferScope,
    input: CommandAdmission<'_>,
) -> Result<AdmittedGolCommand, GolError> {
    let admission = match input {
        CommandAdmission::Admission(value) => Admission::parse(value)?,
        CommandAdmission::Lineage { proof, command_id } => {
            resume(gateway, &scope, proof, command_id, false).await?
        },
    };

    authorize_admission(gateway, scope, admission).await
}

async fn resume(
    gateway: &impl AuthorizationPort,
    scope: &GolTransferScope,
    proof: &str,
    command_id: Uuid,
    exact: bool,
) -> Result<Admission, GolError> {
    if command_id.is_nil() || !valid_bounded_text(proof, MAX_LINEAGE_BYTES) {
        return Err(GolError::Invalid);
    }

    let response: ResumedAdmission = gateway
        .resume_lineage(&ResumeBody {
            resource: &scope.resource,
            lineage: proof,
            command_id,
            require_exact_handoff: exact.then_some(true),
        })
        .await?;
    Admission::parse(&response.admission).map_err(|_| GolError::Unavailable)
}

async fn authorize_admission(
    gateway: &impl AuthorizationPort,
    scope: GolTransferScope,
    admission: Admission,
) -> Result<AdmittedGolCommand, GolError> {
    let lease =
        open(gateway, &scope, &admission, Some(scope.target.as_str())).await?;
    let admission = match lease.delivery_admission {
        Some(local) => Admission::parse(&local)?,
        None => admission,
    };
    Ok(AdmittedGolCommand {
        scope,
        admission,
        publish_only: false,
    })
}

async fn authorize_execution(
    gateway: &impl AuthorizationPort,
    command: &AdmittedGolCommand,
    contract: &GolExecutionContract,
) -> Result<(), GolError> {
    if command.publish_only {
        return Err(GolError::Denied);
    }

    let lease =
        open(gateway, &command.scope, &command.admission, None).await?;
    contract.check(&lease.symbols)
}

async fn open(
    gateway: &impl AuthorizationPort,
    scope: &GolTransferScope,
    admission: &Admission,
    target: Option<&str>,
) -> Result<GrantedLease, GolError> {
    let request = OpenBody {
        projection_publication_sha256: scope.projection.as_ref(),
        resource: &scope.resource,
        admission,
        metadata_target: target,
    };
    let lease: Lease = tokio::time::timeout(Duration::from_secs(35), async {
        match gateway.open_admission(&request).await {
            Err(GolError::Unavailable) => {
                gateway.open_admission(&request).await
            },
            result => result,
        }
    })
    .await
    .map_err(|_| GolError::Unavailable)??;
    let lease = match lease.0 {
        LeaseStatus::Granted(value) => value,
        LeaseStatus::Retired(status) if status.delivery_retired => {
            return Err(GolError::DeliveryRetired);
        },
        LeaseStatus::Retired(_) => return Err(GolError::Denied),
    };
    if lease.tenant_id != scope.resource.tenant_id.as_ref() ||
        !valid_bounded_text(&lease.context_id, 256) ||
        !valid_bounded_text(&lease.generation_id, 128) ||
        lease.symbols.len() > 4096
    {
        return Err(GolError::Denied);
    }
    let mut keys = BTreeSet::new();
    if lease.symbols.iter().any(|symbol| {
        !valid_selector(&symbol.key) || !keys.insert(symbol.key.as_str())
    }) || target.is_some_and(|target| !keys.contains(target))
    {
        return Err(GolError::Denied);
    }

    Ok(lease)
}

async fn publish<T, E: BrokerDeliveryError, SendFuture>(
    gateway: &impl AuthorizationPort,
    command: &AdmittedGolCommand,
    handoff: Option<GolHandoff<'_>>,
    send: impl FnOnce(Option<GolLineage>) -> SendFuture,
) -> Result<T, GolPublishError<E>>
where
    SendFuture: Future<Output = Result<T, E>>,
{
    publish_scoped(gateway, command, handoff, None, send)
        .await
        .map(|(value, _)| value)
}

async fn publish_scoped<T, E: BrokerDeliveryError, SendFuture>(
    gateway: &impl AuthorizationPort,
    command: &AdmittedGolCommand,
    handoff: Option<GolHandoff<'_>>,
    native_running: Option<checkpoint::NativeRunning<'_>>,
    send: impl FnOnce(Option<GolLineage>) -> SendFuture,
) -> Result<(T, Option<NativeAuthorization>), GolPublishError<E>>
where
    SendFuture: Future<Output = Result<T, E>>,
{
    let bound_handoff = handoff
        .as_ref()
        .map(|recipient| recipient.bind(&command.scope))
        .transpose()
        .map_err(GolPublishError::Authorization)?;
    let requires_receipt = bound_handoff.is_some();
    let attested = bound_handoff
        .as_ref()
        .is_some_and(|handoff| handoff.input_digest.is_some());
    let lease = open(
        gateway,
        &command.scope,
        &command.admission,
        Some(command.scope.target.as_str()),
    )
    .await
    .map_err(GolPublishError::Authorization)?;
    let calculation = Calculation {
        resource: &command.scope.resource,
        admission: &command.admission,
        context_id: &lease.context_id,
        generation_id: &lease.generation_id,
    };
    let expects_native_authorization = native_running.is_some();
    let request = Begin {
        calculation: &calculation,
        native_running,
        effects: [Effect {
            operation: "transfer",
            target: command.scope.target.as_str(),
            destination: "kafka",
            purpose: "pipeline_dispatch",
            handoff: bound_handoff,
        }],
    };
    let mut decision = if attested {
        gateway.begin_attested_transfer(&request).await
    } else {
        gateway.begin_transfer(&request).await
    }
    .map_err(GolPublishError::Authorization)?;
    let permit = TransferPermit::from_decision(
        decision.allowed,
        decision.permit.as_deref(),
    )
    .map_err(GolPublishError::Authorization)?;
    let proof = take_receipt(decision.receipts.take(), requires_receipt);

    let proof = match proof {
        Ok(proof) => proof,
        Err(error) => {
            let completion =
                finish(gateway, &calculation, permit, false).await;
            return Err(GolPublishError::Authorization(
                completion.err().unwrap_or(error),
            ));
        },
    };
    match send(proof).await {
        Ok(value) => {
            let completion = if expects_native_authorization {
                recover_native_completion(gateway, &calculation, permit)
                    .await
                    .map(Some)
            } else {
                finish(gateway, &calculation, permit, true).await
            };
            completion
                .map(|authorization| (value, authorization))
                .map_err(GolPublishError::Completion)
        },
        Err(error) => {
            let completion = if error.is_confirmed_rejection() {
                finish(gateway, &calculation, permit, false).await.err()
            } else {
                None
            };
            Err(GolPublishError::Broker { error, completion })
        },
    }
}

// Keep a validated permit distinct from admissions, lineage and checkpoints.
// The same permit is reused only for idempotent native completion recovery.
#[derive(Clone, Copy)]
struct TransferPermit<'a>(&'a str);

impl<'a> TransferPermit<'a> {
    fn from_decision(
        allowed: bool,
        permit: Option<&'a str>,
    ) -> Result<Self, GolError> {
        permit
            .filter(|value| {
                allowed && valid_bounded_text(value, MAX_PERMIT_BYTES)
            })
            .map(Self)
            .ok_or(GolError::Denied)
    }
}

async fn recover_native_completion(
    gateway: &impl AuthorizationPort,
    calculation: &Calculation<'_>,
    permit: TransferPermit<'_>,
) -> Result<NativeAuthorization, GolError> {
    let deadline = Instant::now() + NATIVE_COMPLETION_BUDGET;
    let mut backoff = NATIVE_COMPLETION_FIRST_BACKOFF;
    while Instant::now() < deadline {
        let attempt = deadline.min(Instant::now() + NATIVE_COMPLETION_ATTEMPT);
        match timeout_at(attempt, finish(gateway, calculation, permit, true))
            .await
        {
            Ok(Ok(Some(proof))) => return Ok(proof),
            Ok(Ok(None) | Err(GolError::Unavailable)) | Err(_) => {},
            Ok(Err(error)) => return Err(error),
        }

        sleep_until(deadline.min(Instant::now() + backoff)).await;
        backoff = (backoff * 2).min(NATIVE_COMPLETION_MAX_BACKOFF);
    }

    Err(GolError::Unavailable)
}

fn take_receipt(
    receipts: Option<serde_json::Value>,
    required: bool,
) -> Result<Option<GolLineage>, GolError> {
    let Some(serde_json::Value::Array(mut values)) = receipts else {
        return Err(GolError::Denied);
    };
    if values.len() != 1 {
        return Err(GolError::Denied);
    }
    match values.pop() {
        Some(serde_json::Value::String(value))
            if valid_bounded_text(&value, MAX_LINEAGE_BYTES) =>
        {
            Ok(required.then_some(GolLineage(value)))
        },
        Some(serde_json::Value::Null) if !required => Ok(None),
        _ => Err(GolError::Denied),
    }
}

async fn finish(
    gateway: &impl AuthorizationPort,
    calculation: &Calculation<'_>,
    permit: TransferPermit<'_>,
    succeeded: bool,
) -> Result<Option<NativeAuthorization>, GolError> {
    let result: Completed = gateway
        .finish_transfer(&Finish {
            calculation,
            completion: permit.0,
            succeeded,
        })
        .await?;
    if !result.allowed {
        return Err(GolError::Denied);
    }
    if !succeeded && result.native_authorization.is_some() {
        return Err(GolError::Denied);
    }
    result
        .native_authorization
        .map(NativeAuthorization::parse)
        .transpose()
        .map_err(|_| GolError::Denied)
}
