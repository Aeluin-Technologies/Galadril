//! Authorized and durably audited tenant upload orchestration.

use std::collections::BTreeMap;
use std::sync::{Arc, OnceLock};
use std::time::Duration;

use anyhow::{Context, Result, bail, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use galadril_registry::domain::acquisition::{Source, SourceState};
use sha2::{Digest, Sha256};
use uuid::Uuid;

use crate::application::ports::upload_journal::{
    Delivery, DeliveryLocator, UploadJournal,
};
use crate::application::ports::upload_policy::{
    DestinationUnavailable, UploadPolicy, context_hash,
};
use crate::application::ports::upload_store::{
    UploadAdmission, UploadAudience, UploadFinalization, UploadStore,
};
use crate::application::usecases::audit::{
    AuditAction, AuditOperation, AuditService, AuditTarget,
};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::identity::{
    IdentityService, IdentityUnavailable,
};
use crate::domain::key::{sanitize_upload_group, sanitize_upload_request};
use crate::domain::upload::{Declaration, Session, State};

const SOURCE_PREFIX: &str = "acquisition:";
const MAX_CAPTURE_BYTES: i64 = 8 * 1024 * 1024;

/// Checks current Registry ownership, generation, route and operator policy.
#[async_trait::async_trait]
pub(crate) trait SourceGuard: Send + Sync {
    /// Returns false for a stale source and propagates authority failures.
    async fn active(&self, session: &Session) -> Result<bool>;
}

async fn source_active(
    guard: Option<&dyn SourceGuard>,
    session: &Session,
) -> Result<bool> {
    if !session.issuer.starts_with(SOURCE_PREFIX) {
        return Ok(true);
    }
    match guard {
        Some(authority) if !session.extension => {
            authority.active(session).await
        },
        _ => Ok(false),
    }
}

/// Read-only journal for authorization, attachments and GOL recovery.
/// Acquisition objects are invisible until the live authority is bound.
pub(crate) struct GuardedJournal {
    inner: Arc<dyn UploadJournal>,
    guard: OnceLock<Arc<dyn SourceGuard>>,
}

impl GuardedJournal {
    /// Create a restricted view before constructing dependent services.
    pub(crate) fn new(inner: Arc<dyn UploadJournal>) -> Self {
        Self {
            inner,
            guard: OnceLock::new(),
        }
    }

    /// Bind source validation exactly once during startup.
    ///
    /// # Errors
    ///
    /// Rejects replacement of a previously installed authority.
    pub(crate) fn bind(&self, guard: Arc<dyn SourceGuard>) -> Result<()> {
        self.guard
            .set(guard)
            .map_err(|_| anyhow::anyhow!("Source guard already bound"))
    }

    async fn visible(&self, session: &Session) -> Result<bool> {
        source_active(self.guard.get().map(Arc::as_ref), session).await
    }
}

#[async_trait::async_trait]
impl UploadJournal for GuardedJournal {
    async fn delivery(
        &self,
        locator: DeliveryLocator<'_>,
    ) -> Result<Delivery> {
        let delivery = self.inner.delivery(locator).await?;
        let session = match &delivery {
            Delivery::Current(ticket) => &ticket.0,
            Delivery::Pending(session) => session.as_ref(),
            Delivery::Denied | Delivery::Retired => return Ok(delivery),
        };
        if session.issuer.starts_with(SOURCE_PREFIX) {
            if session.extension {
                return Ok(Delivery::Denied);
            }
            let guard =
                self.guard.get().context("Source authority unavailable")?;
            if !guard.active(session).await? {
                return Ok(Delivery::Retired);
            }
        }
        Ok(delivery)
    }

    async fn find(&self, tenant: &str, key: &str) -> Result<Option<Session>> {
        let row = self.inner.find(tenant, key).await?;
        if let Some(session) = &row &&
            !self.visible(session).await?
        {
            return Ok(None);
        }
        Ok(row)
    }

    async fn by_object(
        &self,
        tenant: &str,
        object: &str,
    ) -> Result<Option<(Session, QueryContext)>> {
        let row = self.inner.by_object(tenant, object).await?;
        if let Some((session, _)) = &row &&
            !self.visible(session).await?
        {
            return Ok(None);
        }
        Ok(row)
    }

    async fn reserve(&self, _: &Session, _: &QueryContext) -> Result<Session> {
        bail!("Read-only upload journal")
    }

    async fn claim_expired(&self, _: i64) -> Result<Option<Session>> {
        bail!("Read-only upload journal")
    }

    async fn save(&self, _: &mut Session) -> Result<()> {
        bail!("Read-only upload journal")
    }
}

fn now_ms() -> Result<i64> {
    Ok(i64::try_from(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_millis(),
    )?)
}

async fn audit_result<T>(
    operation: AuditOperation,
    result: Result<T>,
    reason: &str,
) -> Result<T> {
    match result {
        Ok(value) => {
            operation.succeeded().await?;
            Ok(value)
        },
        Err(error) => {
            operation.failed(reason).await?;
            Err(error)
        },
    }
}
const UPLOAD_URL_TTL: Duration = Duration::from_secs(15 * 60);

/// Server-derived transport identity, never supplied in an upload payload.
#[derive(Clone, Copy)]
pub struct Origin<'a> {
    pub issuer: &'a str,
    pub capability: Option<(&'a str, &'a str)>,
}

impl<'a> Origin<'a> {
    fn external(self) -> Result<Self> {
        ensure!(
            !self.issuer.trim().starts_with(SOURCE_PREFIX),
            "Reserved upload issuer"
        );
        Ok(self)
    }

    pub fn direct(issuer: &'a str) -> Self {
        Self {
            issuer,
            capability: None,
        }
    }

    fn permits(self, route: &crate::domain::upload::Route) -> bool {
        !self.issuer.trim().is_empty() &&
            self.capability.is_none_or(|(id, version)| {
                route.capability_id.as_deref() == Some(id) &&
                    route.capability_version.as_deref() == Some(version)
            })
    }
}

/// A group and its authenticated interactive or extension source.
#[derive(Clone, Copy)]
pub struct StageScope<'a> {
    pub group: Option<&'a str>,
    pub origin: Origin<'a>,
}
impl<'a> StageScope<'a> {
    pub fn direct(group: Option<&'a str>, issuer: &'a str) -> Self {
        Self {
            group,
            origin: Origin::direct(issuer),
        }
    }
}

/// Stable direct-upload coordinates returned to a GraphQL client.
pub struct StagingUpload {
    pub stage_status: &'static str,
    pub upload_url: String,
    pub headers: BTreeMap<String, String>,
    pub staging_key: String,
}

/// A staged capability and its explicitly scoped production destination.
pub struct UploadDestination<'a> {
    pub staging_key: &'a str,
    pub target_name: &'a str,
    pub group_id: Option<&'a str>,
}

/// Coordinates for a single immutable transfer, derived before its first
/// audit.
struct Reservation<'a> {
    source: Option<&'a Source>,
    group: &'a str,
    staging: String,
    object: String,
    file: Declaration,
}

impl<'a> Reservation<'a> {
    fn for_source(
        tenant: &str,
        source: &'a Source,
        observation: &str,
        bytes: &[u8],
    ) -> Result<Self> {
        let spec = &source.spec;
        spec.validate()?;
        ensure!(
            source.state == SourceState::Active &&
                source.version > 0 &&
                !source.owner.trim().is_empty() &&
                source.id.len() <= 63 &&
                source
                    .id
                    .as_bytes()
                    .first()
                    .is_some_and(u8::is_ascii_lowercase) &&
                source.id.bytes().all(|c| c.is_ascii_lowercase() ||
                    c.is_ascii_digit() ||
                    matches!(c, b'_' | b'-')),
            "Invalid source"
        );
        let group = sanitize_upload_group(Some(&spec.group))?;
        let size = i64::try_from(bytes.len())?;
        ensure!(
            group == spec.group &&
                (1..=MAX_CAPTURE_BYTES).contains(&size) &&
                observation.len() == 64 &&
                observation
                    .bytes()
                    .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f')),
            "Invalid observation"
        );

        // Bind the retry key to the upstream identity, independently of
        // the bytes. A changed checksum must conflict with the first write.
        let key = Sha256::digest(serde_json::to_vec(&(
            "galadril.acquisition.v1",
            tenant,
            &source.id,
            source.version,
            &spec.revision_id,
            observation,
        ))?);
        let id = Uuid::from_slice(
            key.get(..16).context("Invalid source reference")?,
        )?;
        let file = Declaration {
            name: spec.file_name.clone(),
            mime: spec.media_type.clone(),
            size,
            checksum: STANDARD.encode(Sha256::digest(bytes)),
            idempotency_key: id.to_string(),
            pipeline_id: Some(spec.pipeline_id.clone()),
            revision_id: Some(spec.revision_id.clone()),
            source_id: Some(spec.source_id.clone()),
            metadata: BTreeMap::new(),
        };
        let mut reservation = Self::new(tenant, &source.owner, group, file)?;
        reservation.source = Some(source);
        Ok(reservation)
    }

    fn new(
        tenant: &str,
        user: &str,
        group: &'a str,
        file: Declaration,
    ) -> Result<Self> {
        file.validate()?;
        let name = sanitize_upload_request(tenant, Some(group), &file.name)?;
        ensure!(name.object_name() == file.name, "Invalid file name");
        let opaque = Sha256::digest(serde_json::to_vec(&(
            tenant,
            user,
            &file.idempotency_key,
        ))?);
        let nonce = Uuid::from_slice(
            opaque.get(..16).context("Invalid upload reference")?,
        )?
        .simple();
        let staging =
            format!("{tenant}/{}/{group}/{nonce}", urlencoding::encode(user));
        let object = format!("{tenant}/raw/{group}/{nonce}/{}", file.name);
        Ok(Self {
            source: None,
            group,
            staging,
            object,
            file,
        })
    }
}

/// Correlate retries and denials without exporting a filename, caller-supplied
/// request ID or usable storage coordinate to audit and telemetry.
fn audit_reference(staging: &str) -> String {
    format!("{:x}", Sha256::digest(staging.as_bytes()))
}

/// Coordinates upload authorization, storage promotion, SpiceDB, and audit.
pub struct UploadService {
    store: Arc<dyn UploadStore>,
    identity: Arc<IdentityService>,
    auth: Arc<dyn Authorization>,
    audit: Arc<AuditService>,
    admission: Arc<dyn UploadAdmission>,
    journal: Arc<dyn UploadJournal>,
    policy: Arc<dyn UploadPolicy>,
    source_guard: Option<Arc<dyn SourceGuard>>,
}

impl UploadService {
    /// Creates an upload service from reusable security and storage ports.
    pub fn new(
        store: Arc<dyn UploadStore>,
        identity: Arc<IdentityService>,
        auth: Arc<dyn Authorization>,
        audit: Arc<AuditService>,
        admission: Arc<dyn UploadAdmission>,
        journal: Arc<dyn UploadJournal>,
        policy: Arc<dyn UploadPolicy>,
    ) -> Self {
        Self {
            store,
            identity,
            auth,
            audit,
            admission,
            journal,
            policy,
            source_guard: None,
        }
    }

    /// Bind the live authority for server-only acquisition sessions.
    pub(crate) fn with_source_guard(
        mut self,
        guard: Arc<dyn SourceGuard>,
    ) -> Self {
        self.source_guard = Some(guard);
        self
    }

    async fn source_active(&self, session: &Session) -> Result<bool> {
        source_active(self.source_guard.as_deref(), session).await
    }

    /// Persists an attempt before checking live identity and ingest access.
    /// Checks group access only after a negative tenant permission decision.
    async fn begin_authorized(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        action: AuditAction,
        staging: &str,
        group_id: &str,
    ) -> Result<crate::application::usecases::audit::AuditOperation> {
        let operation = self
            .audit
            .begin(
                tenant_id,
                user_id,
                AuditTarget::new(action, "raw", audit_reference(staging)),
                context,
            )
            .await?;
        if let Err(error) = self.identity.verify_user(tenant_id, user_id).await
        {
            operation.denied("identity_denied").await?;
            return Err(error);
        }
        let decision =
            self.allowed(tenant_id, user_id, group_id, context).await;
        match decision {
            Ok(true) => Ok(operation),
            Ok(false) => {
                operation.denied("authorization_denied").await?;
                bail!("Authorization denied");
            },
            Err(error) => {
                operation.failed("authorization_dependency_failed").await?;
                Err(error)
            },
        }
    }

    async fn allowed(
        &self,
        tenant_id: &str,
        user_id: &str,
        group_id: &str,
        context: &QueryContext,
    ) -> Result<bool> {
        let tenant_decision = self
            .auth
            .is_authorized(
                user_id,
                tenant_id,
                Permission::Ingest,
                "tenant",
                tenant_id,
                Some(context),
            )
            .await;
        match tenant_decision {
            Ok(true) => Ok(true),
            Ok(false) => {
                self.auth
                    .is_authorized(
                        user_id,
                        tenant_id,
                        Permission::Ingest,
                        "group",
                        &format!("{tenant_id}/{group_id}"),
                        Some(context),
                    )
                    .await
            },
            Err(error) => Err(error),
        }
    }

    async fn reserve(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        origin: Origin<'_>,
        reservation: Reservation<'_>,
    ) -> Result<Session> {
        let Reservation {
            source,
            group,
            staging,
            object,
            file,
        } = reservation;
        if source.is_none() {
            origin.external()?;
        }
        let route = self
            .policy
            .resolve(tenant, user, context, group, &file, &object)
            .await?;
        ensure!(origin.permits(&route), "Upload source unavailable");
        let proposed = Session {
            tenant: tenant.into(),
            owner: user.into(),
            group: group.into(),
            context_hash: context_hash(context)?,
            staging,
            object,
            file,
            route,
            generation: 0,
            state: State::Reserved,
            lease_until: 0,
            attempt: String::new(),
            expires: now_ms()?.saturating_add(3_600_000),
            delegation: Uuid::new_v4().simple().to_string(),
            staging_etag: String::new(),
            object_etag: String::new(),
            admission_hash: Vec::new(),
            delivery_hash: Vec::new(),
            issuer: origin.issuer.into(),
            extension: origin.capability.is_some(),
            reason: None,
        };
        if let Some(source) = source {
            let spec = &source.spec;
            ensure!(
                !proposed.route.attach_only &&
                    proposed.route.pipeline_id == spec.pipeline_id &&
                    proposed.route.revision_id == spec.revision_id &&
                    proposed.route.source_id == spec.source_id &&
                    proposed.route.ontology_id == spec.ontology_id &&
                    proposed.route.symbol_key == spec.symbol_key,
                "Source route changed"
            );
            ensure!(self.source_active(&proposed).await?, "Source inactive");
        }
        let mut background = context.clone();
        background.mfa_verified = false;
        let session = self.journal.reserve(&proposed, &background).await?;
        ensure!(
            session.same_request(&proposed) &&
                (matches!(
                    session.state,
                    State::Admitted | State::Publishing | State::Published
                ) || (session.expires > now_ms()? &&
                    !matches!(
                        session.state,
                        State::Rejected | State::Cancelled
                    ))),
            "Upload no longer transferable"
        );
        Ok(session)
    }

    /// Quarantine one observation under its active Registry generation, then
    /// promote it through the same audit and GOL gates as a direct upload.
    ///
    /// # Errors
    ///
    /// Rejects stale authority, mismatched routes and conflicting replays.
    /// Storage and audit failures propagate without acknowledging delivery.
    pub(crate) async fn capture(
        &self,
        tenant: &str,
        source: &Source,
        context: &QueryContext,
        observation: &str,
        bytes: Vec<u8>,
    ) -> Result<()> {
        let reservation =
            Reservation::for_source(tenant, source, observation, &bytes)?;
        let issuer =
            format!("{SOURCE_PREFIX}{}:{}", source.id, source.version);
        let origin = Origin::direct(&issuer);
        let owner = source.owner.as_str();
        let group = reservation.group;
        let operation = self
            .begin_authorized(
                tenant,
                owner,
                context,
                AuditAction::RequestStagingUpload,
                &reservation.staging,
                group,
            )
            .await?;
        let result = async {
            let session = self
                .reserve(tenant, owner, context, origin, reservation)
                .await?;
            if session.state == State::Reserved {
                self.store
                    .stage_bytes(&session.staging, &session.file.mime, bytes)
                    .await?;
            }
            Ok(session.staging)
        }
        .await;
        let staging =
            audit_result(operation, result, "source_staging_failed").await?;
        self.complete_bound(
            tenant,
            owner,
            origin,
            context,
            UploadDestination {
                staging_key: &staging,
                target_name: &source.spec.file_name,
                group_id: Some(group),
            },
        )
        .await?;
        Ok(())
    }

    /// Stages a validated inline control under the same reservation rules.
    ///
    /// # Errors
    ///
    /// Rejects invalid control coordinates, stale routes and unavailable
    /// storage.
    pub async fn stage_scenario_replay(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        scope: StageScope<'_>,
        name: &str,
        control: String,
    ) -> Result<String> {
        self.admission
            .validate_scenario_replay(&control)
            .map_err(|_| anyhow::anyhow!("Invalid scenario replay"))?;
        let group = sanitize_upload_group(scope.group)?;
        let command: serde_json::Value = serde_json::from_str(&control)?;
        let partition = command
            .get("galadril_partition")
            .context("Missing partition")?;
        let coordinate = |key: &str| {
            partition
                .get(key)
                .and_then(serde_json::Value::as_str)
                .context("Missing partition coordinate")
        };
        let file = Declaration {
            name: name.into(),
            mime: "text/plain".into(),
            size: i64::try_from(control.len())?,
            checksum: STANDARD.encode(Sha256::digest(control.as_bytes())),
            idempotency_key: coordinate("request_id")?.into(),
            pipeline_id: None,
            revision_id: None,
            source_id: None,
            metadata: BTreeMap::new(),
        };
        let reservation = Reservation::new(tenant, user, group, file)?;
        let operation = self
            .begin_authorized(
                tenant,
                user,
                context,
                AuditAction::RequestStagingUpload,
                &reservation.staging,
                group,
            )
            .await?;
        let result = async {
            let session = self
                .reserve(tenant, user, context, scope.origin, reservation)
                .await?;
            ensure!(
                coordinate("pipeline")? == session.route.pipeline_id &&
                    coordinate("revision")? == session.route.revision_id,
                "Scenario route mismatch"
            );
            if session.state == State::Reserved {
                self.store.stage_control(&session.staging, control).await?;
            }
            Ok(session.staging)
        }
        .await;
        audit_result(operation, result, "scenario_staging_failed").await
    }

    /// Signs an immutable, quota-reserved declaration.
    ///
    /// # Errors
    ///
    /// Rejects unauthorized actors, ambiguous destinations and conflicting
    /// retries.
    pub async fn request_staging_upload(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        scope: StageScope<'_>,
        file: Declaration,
    ) -> Result<StagingUpload> {
        let group = sanitize_upload_group(scope.group)?;
        let reservation = Reservation::new(tenant, user, group, file)?;
        let operation = self
            .begin_authorized(
                tenant,
                user,
                context,
                AuditAction::RequestStagingUpload,
                &reservation.staging,
                group,
            )
            .await?;
        let result = async {
            let s = self
                .reserve(tenant, user, context, scope.origin, reservation)
                .await?;
            if s.state != State::Reserved {
                let stage_status = match s.state {
                    State::Admitted | State::Publishing | State::Published => {
                        "admitted"
                    },
                    State::Promoting => "promoting",
                    State::Verifying => "verifying",
                    _ => anyhow::bail!("Upload no longer transferable"),
                };
                return Ok(StagingUpload {
                    stage_status,
                    upload_url: String::new(),
                    headers: BTreeMap::new(),
                    staging_key: s.staging,
                });
            }
            let remaining = Duration::from_millis(u64::try_from(
                s.expires.saturating_sub(now_ms()?),
            )?);
            let (upload_url, headers) = self
                .store
                .presign_upload(
                    &s.staging,
                    UPLOAD_URL_TTL.min(remaining),
                    &s.file,
                    if s.extension {
                        UploadAudience::Extension
                    } else {
                        UploadAudience::Interactive
                    },
                )
                .await?;
            Ok(StagingUpload {
                stage_status: "reserved",
                upload_url,
                headers,
                staging_key: s.staging,
            })
        }
        .await;
        audit_result(operation, result, "upload_reservation_failed").await
    }

    async fn owned(
        &self,
        tenant: &str,
        user: &str,
        origin: Origin<'_>,
        key: &str,
    ) -> Result<Session> {
        let ticket = self
            .journal
            .find(tenant, key)
            .await?
            .context("Upload unavailable")?;
        ensure!(
            ticket.owner == user &&
                ticket.tenant == tenant &&
                ticket.staging == key &&
                ticket.issuer == origin.issuer &&
                ticket.extension == origin.capability.is_some() &&
                origin.permits(&ticket.route),
            "Upload unavailable"
        );
        Ok(ticket)
    }

    async fn revalidate(
        &self,
        s: &Session,
        context: &QueryContext,
    ) -> Result<()> {
        ensure!(
            context_hash(context)? == s.context_hash,
            "Upload context changed"
        );
        self.identity.verify_user(&s.tenant, &s.owner).await?;
        ensure!(
            self.allowed(&s.tenant, &s.owner, &s.group, context).await?,
            "Authorization denied"
        );
        let live = self
            .policy
            .resolve(
                &s.tenant, &s.owner, context, &s.group, &s.file, &s.object,
            )
            .await?;
        ensure!(live == s.route, "Upload contract changed");
        ensure!(self.source_active(s).await?, "Source inactive");
        Ok(())
    }

    /// Only the owner may inspect a still-authorized ticket.
    ///
    /// # Errors
    ///
    /// Rejects unknown or no longer accessible uploads.
    pub async fn status(
        &self,
        tenant: &str,
        user: &str,
        origin: Origin<'_>,
        context: &QueryContext,
        key: &str,
    ) -> Result<(Session, bool)> {
        let mut s = self.owned(tenant, user, origin.external()?, key).await?;
        self.revalidate(&s, context).await?;
        if matches!(
            s.state,
            State::Reserved | State::Verifying | State::Promoting
        ) && s.expires <= now_ms()?
        {
            s.state = State::Rejected;
            s.reason = Some("expired".into());
        }
        let transferred = s.state == State::Reserved &&
            self.store.staging_revision(key).await.is_ok();
        Ok((s, transferred))
    }

    /// Cancellation wins only before the irreversible promotion claim.
    ///
    /// # Errors
    ///
    /// Rejects another owner's key and tickets that have crossed the claim.
    pub async fn cancel(
        &self,
        tenant: &str,
        user: &str,
        origin: Origin<'_>,
        context: &QueryContext,
        key: &str,
    ) -> Result<()> {
        let mut s = self.owned(tenant, user, origin.external()?, key).await?;
        let operation = self
            .begin_authorized(
                tenant,
                user,
                context,
                AuditAction::CancelUpload,
                &s.staging,
                &s.group,
            )
            .await?;
        let result = async {
            ensure!(
                context_hash(context)? == s.context_hash,
                "Upload context changed"
            );
            ensure!(s.cancellable(), "Promotion already claimed");
            if s.state != State::Cancelled {
                s.state = State::Cancelled;
                self.journal.save(&mut s).await?;
            }
            self.store.discard(key).await
        }
        .await;
        audit_result(operation, result, "upload_cancellation_failed").await
    }

    /// Inspects, conditionally promotes, grants ownership and persists audit
    /// before making the ticket visible to Intake. Replays return the same
    /// key.
    ///
    /// # Errors
    ///
    /// Unavailable dependencies, stale claims and denied effects fail closed.
    pub async fn complete_upload(
        &self,
        tenant: &str,
        user: &str,
        origin: Origin<'_>,
        context: &QueryContext,
        destination: UploadDestination<'_>,
    ) -> Result<String> {
        self.complete_bound(
            tenant,
            user,
            origin.external()?,
            context,
            destination,
        )
        .await
    }

    async fn complete_bound(
        &self,
        tenant: &str,
        user: &str,
        origin: Origin<'_>,
        context: &QueryContext,
        destination: UploadDestination<'_>,
    ) -> Result<String> {
        let name = sanitize_upload_request(
            tenant,
            destination.group_id,
            destination.target_name,
        )
        .context("Invalid upload parameters")?;
        let operation = self
            .begin_authorized(
                tenant,
                user,
                context,
                AuditAction::CompleteUpload,
                destination.staging_key,
                name.group_id(),
            )
            .await?;
        let result = async {
            ensure!(
                !origin.issuer.trim().is_empty(),
                "Authentication provenance is missing"
            );
            let mut s = self
                .owned(tenant, user, origin, destination.staging_key)
                .await?;
            ensure!(
                s.group == name.group_id() &&
                    s.file.name == destination.target_name,
                "Staging upload scope does not match destination"
            );
            self.revalidate(&s, context).await?;
            if !matches!(
                s.state,
                State::Admitted | State::Publishing | State::Published
            ) {
                self.promote(&mut s, context).await?;
            }
            Ok(s)
        }
        .await;
        let mut s =
            audit_result(operation, result, "upload_promotion_failed").await?;
        if s.state == State::Promoting {
            self.revalidate(&s, context).await?;
            ensure!(s.expires > now_ms()?, "Upload expired");
            s.state = State::Admitted;
            self.journal.save(&mut s).await?;
        }
        Ok(s.object)
    }

    async fn promote(
        &self,
        s: &mut Session,
        context: &QueryContext,
    ) -> Result<()> {
        let now = now_ms()?;
        ensure!(
            now < s.expires &&
                matches!(
                    s.state,
                    State::Reserved | State::Verifying | State::Promoting
                ) &&
                now >= s.lease_until,
            "Upload unavailable"
        );
        let recovering = s.state == State::Promoting;
        if !recovering {
            s.state = State::Verifying;
        }
        s.lease_until = now.saturating_add(120_000);

        self.journal.save(s).await?;
        let result = self.promote_claim(s, context, recovering).await;
        if result.is_err() {
            s.lease_until = 0;
            self.journal.save(s).await?;
        }
        result
    }

    async fn promote_claim(
        &self,
        s: &mut Session,
        context: &QueryContext,
        recovering: bool,
    ) -> Result<()> {
        let existing = if recovering {
            self.store.promoted(s).await?
        } else {
            None
        };
        if let Some(etag) = existing {
            s.object_etag = etag;
        } else {
            s.staging_etag = self.store.staging_revision(&s.staging).await?;
            ensure!(
                !s.staging_etag.trim().is_empty(),
                "Staged upload is unavailable"
            );
            if self.store.inspect(s).await.is_err() {
                s.reason = Some("inspection_failed".into());
                s.state = State::Rejected;
                bail!("Upload inspection failed")
            }
            self.revalidate(s, context).await?;
            let token = self.admission.issue_ingress(s, context).await?;
            ensure!(!token.trim().is_empty(), "Upload admission unavailable");
            s.admission_hash = Sha256::digest(token.as_bytes()).to_vec();
            s.state = State::Promoting;
            ensure!(s.expires > now_ms()?, "Upload expired");
            self.journal.save(s).await?;
            ensure!(self.source_active(s).await?, "Source inactive");
            let destination = self
                .store
                .finalize_upload(UploadFinalization {
                    digest_hex: &s.file.digest_hex()?,
                    staging_key: &s.staging,
                    staging_revision: &s.staging_etag,
                    gol_admission: &token,
                    destination_key: &s.object,
                    tenant_id: &s.tenant,
                    user_id: &s.owner,
                    authn_issuer: &s.issuer,
                    delegation_id: &s.delegation,
                    tagging_query: Some(&Self::tagging_query(
                        &s.tenant, &s.owner,
                    )),
                })
                .await?;
            ensure!(destination == s.object, "Destination mismatch");
            s.object_etag = self
                .store
                .promoted(s)
                .await?
                .context("Missing promoted revision")?;
        }
        self.revalidate(s, context).await?;
        ensure!(s.expires > now_ms()?, "Upload expired");
        self.journal.save(s).await?;
        let domain = format!("{}/{}", s.tenant, s.group);
        for (relation, subject_type, subject_id) in [
            ("parent", "tenant", s.tenant.as_str()),
            ("domain", "group", domain.as_str()),
            ("owner", "user", s.owner.as_str()),
        ] {
            self.auth
                .upsert_relationship(
                    "raw",
                    &s.object,
                    relation,
                    subject_type,
                    subject_id,
                )
                .await?;
        }
        Ok(())
    }

    /// Reclaim one expired copy. A committed rejection fences finalizers
    /// before contacting S3 or SpiceDB. Any error leaves a durable retry.
    pub(crate) async fn reconcile_one(&self) -> Result<bool> {
        let Some(mut s) = self.journal.claim_expired(now_ms()?).await? else {
            return Ok(false);
        };
        ensure!(s.pending_cleanup(), "Invalid cleanup claim");
        self.store.purge_unadmitted(&s).await?;
        let domain = format!("{}/{}", s.tenant, s.group);
        for (relation, subject_type, subject_id) in [
            ("owner", "user", s.owner.as_str()),
            ("domain", "group", domain.as_str()),
            ("parent", "tenant", s.tenant.as_str()),
        ] {
            self.auth
                .delete_relationship(
                    "raw",
                    &s.object,
                    relation,
                    subject_type,
                    subject_id,
                )
                .await?;
        }
        self.store.discard(&s.staging).await?;
        s.reason = Some("expired".into());
        self.journal.save(&mut s).await?;
        Ok(true)
    }

    /// Builds URL-encoded immutable ownership tags for an ingested object.
    fn tagging_query(tenant_id: &str, owner_id: &str) -> String {
        format!(
            "tenant={}&owner={}",
            urlencoding::encode(tenant_id.trim()),
            urlencoding::encode(owner_id.trim())
        )
    }
}

/// Only the authenticated Intake workload may present storage evidence.
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Evidence {
    tenant: String,
    object_key: String,
    etag: String,
    size: i64,
    media_type: String,
    owner: String,
    issuer: String,
    viewers: Vec<String>,
    delegation_id: String,
    gol_admission: String,
    sha256: String,
    phase: Phase,
    attempt_id: String,
}

#[derive(Clone, Copy, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
enum Phase {
    Read,
    Publish,
    Published,
    Rejected,
}

pub(crate) enum Decision {
    Refused,
    Retry,
    Granted {
        tenant: String,
        route: Box<crate::domain::upload::Route>,
        token: String,
    },
}

impl UploadService {
    /// Revalidates exact storage evidence and current publication authority.
    /// No consumer may publish from a copy observed before terminal audit.
    ///
    /// # Errors
    ///
    /// A failed transaction or a temporarily unavailable authority requires
    /// retry.
    pub(crate) async fn permit(
        &self,
        evidence: &Evidence,
    ) -> Result<Decision> {
        let Some((mut s, mut facts)) = self
            .journal
            .by_object(&evidence.tenant, &evidence.object_key)
            .await?
        else {
            return Ok(Decision::Refused);
        };
        if s.tenant != evidence.tenant ||
            s.object != evidence.object_key ||
            s.route.attach_only ||
            evidence.owner != s.owner ||
            evidence.issuer != s.issuer ||
            !evidence.viewers.is_empty() ||
            evidence.delegation_id != s.delegation ||
            !s.matches_admission(&evidence.gol_admission) ||
            evidence.size != s.file.size ||
            evidence.media_type != s.file.mime ||
            evidence.sha256 != s.file.digest_hex()? ||
            Uuid::parse_str(&evidence.attempt_id).is_err() ||
            !self.source_active(&s).await?
        {
            return Ok(Decision::Refused);
        }
        let now = now_ms()?;
        facts.mfa_verified = false;
        facts.hour_utc = now.div_euclid(3_600_000).rem_euclid(24);
        if s.state == State::Promoting && s.expires > now {
            // Recover only an already-created, exact object after process
            // loss.
            if s.lease_until <= now &&
                self.store.promoted(&s).await?.as_deref() ==
                    Some(evidence.etag.as_str())
            {
                self.complete_bound(
                    &s.tenant,
                    &s.owner,
                    Origin {
                        issuer: &s.issuer,
                        capability: if s.extension {
                            s.route
                                .capability_id
                                .as_deref()
                                .zip(s.route.capability_version.as_deref())
                        } else {
                            None
                        },
                    },
                    &facts,
                    UploadDestination {
                        staging_key: &s.staging,
                        target_name: &s.file.name,
                        group_id: Some(&s.group),
                    },
                )
                .await?;
            }
            return Ok(Decision::Retry);
        }
        if evidence.etag != s.object_etag ||
            !matches!(s.state, State::Admitted | State::Publishing)
        {
            return Ok(Decision::Refused);
        }
        let attempt = evidence.attempt_id.as_str();
        if !s.permits(attempt, now) {
            return Ok(Decision::Retry);
        }
        if let Err(error) =
            self.identity.verify_user(&s.tenant, &s.owner).await
        {
            if error.is::<IdentityUnavailable>() {
                return Ok(Decision::Refused);
            }
            return Err(error);
        }
        if context_hash(&facts)? != s.context_hash ||
            !self.allowed(&s.tenant, &s.owner, &s.group, &facts).await?
        {
            return Ok(Decision::Refused);
        }
        let resolved = self
            .policy
            .resolve(&s.tenant, &s.owner, &facts, &s.group, &s.file, &s.object)
            .await;
        match resolved {
            Ok(route) if route == s.route => {},
            Ok(_) => return Ok(Decision::Refused),
            Err(error) if error.is::<DestinationUnavailable>() => {
                return Ok(Decision::Refused);
            },
            Err(error) => return Err(error),
        }
        if !matches!(evidence.phase, Phase::Read) {
            if s.attempt.is_empty() {
                return Ok(Decision::Refused);
            }
            if s.attempt != attempt || s.lease_until <= now {
                return Ok(Decision::Retry);
            }
        }
        if !self.admission.authorize_dispatch(&s, &facts).await? ||
            !self.source_active(&s).await?
        {
            return Ok(Decision::Refused);
        }
        let token = match evidence.phase {
            Phase::Read => {
                s.reserve_reader(attempt, now)?;
                let token = self.admission.issue_ingress(&s, &facts).await?;
                ensure!(!token.is_empty(), "Missing renewed admission");
                s.delivery_hash = Sha256::digest(token.as_bytes()).to_vec();
                self.journal.save(&mut s).await?;
                token
            },
            Phase::Rejected => {
                s.reject_records(attempt, now)?;
                self.audit
                    .begin(
                        &s.tenant,
                        &s.owner,
                        AuditTarget::new(
                            AuditAction::ValidateUploadRecords,
                            "raw",
                            audit_reference(&s.staging),
                        ),
                        &facts,
                    )
                    .await?
                    .denied("invalid_records")
                    .await?;
                self.journal.save(&mut s).await?;
                String::new()
            },
            Phase::Publish => {
                s.claim(attempt, now)?;
                self.journal.save(&mut s).await?;
                String::new()
            },
            Phase::Published => {
                s.finish(attempt, now)?;
                self.journal.save(&mut s).await?;
                String::new()
            },
        };
        Ok(Decision::Granted {
            tenant: s.tenant,
            route: Box::new(s.route),
            token,
        })
    }
}

#[cfg(test)]
#[path = "../../../tests/support/gol_upload.rs"]
mod gol_upload_tests;

#[cfg(test)]
#[path = "../../../tests/support/source_upload.rs"]
mod source_upload_tests;

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use anyhow::{Result, anyhow, ensure};

    use super::*;
    use crate::application::test_support::{
        AuthorizationDecision, TestAuthorization, audit, identity,
    };

    struct ScopedAuthorization;

    #[async_trait::async_trait]
    impl Authorization for ScopedAuthorization {
        async fn upsert_relationship(
            &self,
            _resource_type: &str,
            _resource_id: &str,
            _relation: &str,
            _subject_type: &str,
            _subject_id: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn delete_relationship(
            &self,
            _resource_type: &str,
            _resource_id: &str,
            _relation: &str,
            _subject_type: &str,
            _subject_id: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn is_authorized(
            &self,
            _user_id: &str,
            _tenant_id: &str,
            permission: Permission,
            resource_type: &str,
            resource_id: &str,
            _context: Option<&QueryContext>,
        ) -> Result<bool> {
            Ok(permission == Permission::Ingest &&
                resource_type == "group" &&
                resource_id == "tenant_a/sales")
        }

        async fn invalidate_tenant_cache(&self, _tenant_id: &str) {}
    }

    #[derive(Debug, Clone, PartialEq, Eq)]
    pub(super) struct FinalizationRecord {
        staging_key: String,
        pub(super) destination_key: String,
        tenant_id: String,
        user_id: String,
        pub(super) authn_issuer: String,
        delegation_id: String,
        tagging_query: Option<String>,
    }

    #[derive(Default)]
    pub(super) struct MemoryUploadStore {
        pub(super) observations: Mutex<Vec<(String, Vec<u8>)>>,
        controls: Mutex<Vec<(String, String)>>,
        pub(super) presigned_keys: Mutex<Vec<String>>,
        pub(super) finalizations: Mutex<Vec<FinalizationRecord>>,
    }

    pub(super) struct PermittedAdmission;
    #[async_trait::async_trait]
    impl UploadAdmission for PermittedAdmission {
        fn validate_scenario_replay(&self, control: &str) -> Result<()> {
            ensure!(control.contains("galadril_partition"));
            Ok(())
        }

        async fn authorize_dispatch(
            &self,
            session: &crate::domain::upload::Session,
            _: &QueryContext,
        ) -> Result<bool> {
            ensure!(session.issuer.starts_with(SOURCE_PREFIX));
            Ok(true)
        }

        async fn issue_ingress(
            &self,
            _session: &crate::domain::upload::Session,
            _context: &QueryContext,
        ) -> Result<String> {
            Ok("unit-test-admission".into())
        }
    }

    #[async_trait::async_trait]
    impl UploadStore for MemoryUploadStore {
        async fn stage_bytes(
            &self,
            _: &str,
            mime: &str,
            bytes: Vec<u8>,
        ) -> Result<()> {
            self.observations
                .lock()
                .map_err(|_| anyhow!("poisoned"))?
                .push((mime.to_owned(), bytes));
            Ok(())
        }

        async fn stage_control(
            &self,
            key: &str,
            control: String,
        ) -> Result<()> {
            self.controls
                .lock()
                .map_err(|error| anyhow!("{error}"))?
                .push((key.to_owned(), control));
            Ok(())
        }

        async fn staging_revision(&self, _key: &str) -> Result<String> {
            Ok("unit-test-etag".into())
        }

        async fn presign_upload(
            &self,
            key: &str,
            _expires_in: Duration,
            _: &crate::domain::upload::Declaration,
            _: crate::application::ports::upload_store::UploadAudience,
        ) -> Result<(String, std::collections::BTreeMap<String, String>)>
        {
            self.presigned_keys
                .lock()
                .map_err(|error| {
                    anyhow!("upload test lock poisoned: {error}")
                })?
                .push(key.to_owned());
            Ok((
                format!("https://s3/{key}"),
                std::collections::BTreeMap::new(),
            ))
        }

        async fn promoted(
            &self,
            _: &crate::domain::upload::Session,
        ) -> Result<Option<String>> {
            Ok(Some("final".into()))
        }

        async fn inspect(
            &self,
            _: &crate::domain::upload::Session,
        ) -> Result<()> {
            Ok(())
        }

        async fn discard(&self, _: &str) -> Result<()> {
            Ok(())
        }

        async fn finalize_upload(
            &self,
            request: UploadFinalization<'_>,
        ) -> Result<String> {
            self.finalizations
                .lock()
                .map_err(|error| {
                    anyhow!("upload test lock poisoned: {error}")
                })?
                .push(FinalizationRecord {
                    staging_key: request.staging_key.to_owned(),
                    destination_key: request.destination_key.to_owned(),
                    tenant_id: request.tenant_id.to_owned(),
                    user_id: request.user_id.to_owned(),
                    authn_issuer: request.authn_issuer.to_owned(),
                    delegation_id: request.delegation_id.to_owned(),
                    tagging_query: request.tagging_query.map(str::to_owned),
                });
            Ok(request.destination_key.to_owned())
        }
    }

    #[tokio::test]
    async fn direct_stage_cannot_forge_a_source_issuer() -> Result<()> {
        use crate::application::ports::upload_journal::fixture::{
            Journal, Policy,
        };
        let store = Arc::new(MemoryUploadStore::default());
        let service = UploadService::new(
            Arc::clone(&store) as _,
            identity(true),
            TestAuthorization::new(AuthorizationDecision::Allow),
            audit().0,
            Arc::new(PermittedAdmission),
            Arc::new(Journal::default()),
            Arc::new(Policy),
        );
        for capability in [None, Some(("fixture.observe", "1"))] {
            let scope = StageScope {
                group: None,
                origin: Origin {
                    issuer: "acquisition:weather:1",
                    capability,
                },
            };
            ensure!(
                service
                    .request_staging_upload(
                        "tenant_a",
                        "user_a",
                        &QueryContext::default(),
                        scope,
                        Declaration::fixture("weather.txt"),
                    )
                    .await
                    .is_err()
            );
        }
        ensure!(
            store
                .presigned_keys
                .lock()
                .map_err(|_| anyhow!("poisoned"))?
                .is_empty()
        );
        Ok(())
    }

    #[tokio::test]
    async fn upload_lifecycle_is_authorized_owned_and_durably_audited()
    -> Result<()> {
        let store = Arc::new(MemoryUploadStore::default());
        let authorization =
            TestAuthorization::new(AuthorizationDecision::Allow);
        let (audit, audit_store) = audit();
        let service = UploadService::new(
            Arc::clone(&store) as _,
            identity(true),
            Arc::clone(&authorization) as _,
            audit,
            Arc::new(PermittedAdmission),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
        );
        let context = QueryContext {
            request_id: "request-upload".to_owned(),
            ..QueryContext::default()
        };
        let staging = service
            .request_staging_upload(
                "tenant_a",
                "user_a",
                &context,
                StageScope::direct(None, "https://issuer.example"),
                Declaration::fixture("image.png"),
            )
            .await?;
        ensure!(staging.staging_key.starts_with("tenant_a/user_a/"));
        ensure!(staging.upload_url.ends_with(&staging.staging_key));
        ensure!(
            service
                .complete_upload(
                    "tenant_a",
                    "user_a",
                    Origin::direct("https://issuer.example"),
                    &context,
                    UploadDestination {
                        staging_key: &staging.staging_key,
                        target_name: "image.png",
                        group_id: Some("sales"),
                    },
                )
                .await
                .is_err()
        );
        ensure!(
            store
                .finalizations
                .lock()
                .map_err(|error| anyhow!(
                    "upload test lock poisoned: {error}"
                ))?
                .is_empty()
        );
        let destination = service
            .complete_upload(
                "tenant_a",
                "user_a",
                Origin::direct("https://issuer.example"),
                &context,
                UploadDestination {
                    staging_key: &staging.staging_key,
                    target_name: "image.png",
                    group_id: None,
                },
            )
            .await?;
        ensure!(
            destination ==
                format!(
                    "tenant_a/raw/default/{}/image.png",
                    staging
                        .staging_key
                        .rsplit('/')
                        .next()
                        .context("staging nonce")?
                )
        );
        let finalizations = store
            .finalizations
            .lock()
            .map_err(|error| anyhow!("upload test lock poisoned: {error}"))?;
        let finalization =
            finalizations.first().context("missing finalization")?;
        ensure!(finalization.tenant_id == "tenant_a");
        ensure!(finalization.user_id == "user_a");
        ensure!(finalization.authn_issuer == "https://issuer.example");
        ensure!(
            finalization.tagging_query.as_deref() ==
                Some("tenant=tenant_a&owner=user_a")
        );
        ensure!(finalization.delegation_id.len() == 32);
        drop(finalizations);
        let mutations = authorization.mutations.lock().map_err(|error| {
            anyhow!("authorization test lock poisoned: {error}")
        })?;
        ensure!(mutations.len() == 3);
        ensure!(mutations.iter().all(|mutation| {
            mutation.resource_type == "raw" &&
                mutation.resource_id == destination
        }));
        ensure!(mutations.iter().any(|mutation| {
            mutation.relation == "domain" &&
                mutation.subject_type == "group" &&
                mutation.subject_id == "tenant_a/default"
        }));
        drop(mutations);
        let events = audit_store
            .events
            .lock()
            .map_err(|error| anyhow!("audit test lock poisoned: {error}"))?;
        ensure!(events.len() == 6);
        let reference = audit_reference(&staging.staging_key);
        ensure!(events.iter().all(|event| event.resource_id == reference));
        ensure!(
            events
                .iter()
                .all(|event| event.request_id == "request-upload")
        );
        Ok(())
    }

    #[tokio::test]
    async fn denied_upload_never_reaches_storage() -> Result<()> {
        let store = Arc::new(MemoryUploadStore::default());
        let (audit, audit_store) = audit();
        let service = UploadService::new(
            Arc::clone(&store) as _,
            identity(true),
            TestAuthorization::new(AuthorizationDecision::Deny),
            audit,
            Arc::new(PermittedAdmission),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
        );
        ensure!(
            service
                .request_staging_upload(
                    "tenant_a",
                    "user_a",
                    &QueryContext::default(),
                    StageScope::direct(None, "https://issuer.example"),
                    Declaration::fixture("record.csv"),
                )
                .await
                .is_err()
        );
        ensure!(
            store
                .presigned_keys
                .lock()
                .map_err(|error| anyhow!(
                    "upload test lock poisoned: {error}"
                ))?
                .is_empty()
        );
        let events = audit_store
            .events
            .lock()
            .map_err(|error| anyhow!("audit test lock poisoned: {error}"))?;
        ensure!(events.len() == 2);
        ensure!(events.last().map(|event| event.outcome) == Some(crate::application::ports::audit_store::AuditOutcome::Denied));
        Ok(())
    }

    #[tokio::test]
    async fn scenario_staging_requires_validation_and_ingest() -> Result<()> {
        let store = Arc::new(MemoryUploadStore::default());
        let (audit, _) = audit();
        let service = UploadService::new(
            Arc::clone(&store) as _,
            identity(true),
            Arc::new(ScopedAuthorization),
            audit,
            Arc::new(PermittedAdmission),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
        );
        let context = QueryContext::default();
        let control = serde_json::json!({"galadril_partition":{"pipeline":"pipeline","revision":"revision","request_id":Uuid::new_v4().to_string()}}).to_string();
        let stage = |group, value| {
            service.stage_scenario_replay(
                "tenant_a",
                "steward",
                &context,
                StageScope::direct(Some(group), "https://issuer.example"),
                "control.txt",
                value,
            )
        };
        ensure!(stage("returns", control.clone()).await.is_err());
        ensure!(stage("sales", "unapproved".to_owned()).await.is_err());
        let key = stage("sales", control.clone()).await?;
        ensure!(key.starts_with("tenant_a/steward/sales/"));
        let staged =
            store.controls.lock().map_err(|error| anyhow!("{error}"))?;
        ensure!(staged.as_slice() == [(key, control)]);
        Ok(())
    }

    #[tokio::test]
    async fn delegated_upload_cannot_cross_its_authorized_group() -> Result<()>
    {
        let store = Arc::new(MemoryUploadStore::default());
        let (audit, _) = audit();
        let service = UploadService::new(
            Arc::clone(&store) as _,
            identity(true),
            Arc::new(ScopedAuthorization),
            audit,
            Arc::new(PermittedAdmission),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
        );
        let context = QueryContext::default();
        ensure!(
            service
                .request_staging_upload(
                    "tenant_a",
                    "steward",
                    &context,
                    StageScope::direct(
                        Some("returns"),
                        "https://issuer.example"
                    ),
                    Declaration::fixture("record.csv"),
                )
                .await
                .is_err()
        );
        let staging = service
            .request_staging_upload(
                "tenant_a",
                "steward",
                &context,
                StageScope::direct(Some("sales"), "https://issuer.example"),
                Declaration::fixture("record.csv"),
            )
            .await?;
        ensure!(staging.staging_key.starts_with("tenant_a/steward/sales/"));
        ensure!(
            service
                .complete_upload(
                    "tenant_a",
                    "steward",
                    Origin::direct("https://issuer.example"),
                    &context,
                    UploadDestination {
                        staging_key: &staging.staging_key,
                        target_name: "record.csv",
                        group_id: Some("returns"),
                    },
                )
                .await
                .is_err()
        );
        ensure!(
            store
                .finalizations
                .lock()
                .map_err(|error| anyhow!(
                    "upload test lock poisoned: {error}"
                ))?
                .is_empty()
        );
        let destination = service
            .complete_upload(
                "tenant_a",
                "steward",
                Origin::direct("https://issuer.example"),
                &context,
                UploadDestination {
                    staging_key: &staging.staging_key,
                    target_name: "record.csv",
                    group_id: Some("sales"),
                },
            )
            .await?;
        ensure!(
            destination ==
                format!(
                    "tenant_a/raw/sales/{}/record.csv",
                    staging
                        .staging_key
                        .rsplit('/')
                        .next()
                        .context("staging nonce")?
                )
        );
        Ok(())
    }
}
