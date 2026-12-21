//! Authorization use cases using Loth (SpiceDB ReBAC + optional Cedar ABAC).
//!
//! Conventions (SpiceDB standard):
//! - Object types and IDs are separated (type="table", id="entity_states").
//! - Tenant isolation is expressed structurally via relationships, e.g.
//!   `table:entity_states#parent@tenant:t1` (conceptually).
//! - Permission strings come from the repository contract in
//!   `schemas/spicedb`.

mod context;

use std::borrow::Cow;
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, RwLock};

use anyhow::{Context, Result};
use cedar_policy::{
    Authorizer, Context as CedarRequestContext, Decision, Entities, EntityUid,
    PolicySet, Request, RestrictedExpression,
};
use chrono::Timelike as _;
pub use context::QueryContext;
use galadril_telemetry::contract::{
    AuthorizationDecision, ErrorCode, emit_gateway_authorization_check,
};
use loth::engine::LothEngine;
use loth::types::{AuthError, CedarContext, CedarContextBuilder};

use super::relationship_retry::resilient_structural_check;
use crate::application::ports::iam_store::IamStore;
use crate::domain::validate_tenant_id;

fn authorization_error(code: ErrorCode) {
    let mut buffer = uuid::Uuid::encode_buffer();
    let occurrence =
        uuid::Uuid::new_v4().hyphenated().encode_lower(&mut buffer);
    emit_gateway_authorization_check(
        AuthorizationDecision::Error,
        Some(code),
        Some(occurrence),
    );
}

/// Custom authorization context evaluated by the Cedar policy engine.
#[derive(Debug, Default, Clone)]
pub struct GaladrilAuthContext;

impl<'a> CedarContext<'a> for GaladrilAuthContext {
    fn write_to(
        &self,
        _out: &mut CedarContextBuilder<'a>,
    ) -> Result<(), AuthError> {
        Ok(())
    }
}

/// Canonical permissions exposed by the authorization layer.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[expect(
    dead_code,
    reason = "canonical schema permissions include future mutations"
)]
pub enum Permission {
    Use,
    View,
    Edit,
    Delete,
    Share,
    Manage,
    Ingest,
    Execute,
    Materialize,
    Publish,
    CreateDocument,
    CreateOntology,
    CreatePipeline,
    CreateConversation,
}

/// Authorization boundary consumed by domain services and test doubles.
#[async_trait::async_trait]
pub trait Authorization: Send + Sync {
    /// Creates or refreshes one canonical SpiceDB relationship.
    async fn upsert_relationship(
        &self,
        resource_type: &str,
        resource_id: &str,
        relation: &str,
        subject_type: &str,
        subject_id: &str,
    ) -> Result<()>;

    /// Deletes one canonical SpiceDB relationship.
    async fn delete_relationship(
        &self,
        resource_type: &str,
        resource_id: &str,
        relation: &str,
        subject_type: &str,
        subject_id: &str,
    ) -> Result<()>;

    /// Applies SpiceDB and then tenant Cedar restrictions to one operation.
    async fn is_authorized(
        &self,
        user_id: &str,
        tenant_id: &str,
        permission: Permission,
        resource_type: &str,
        resource_id: &str,
        context: Option<&QueryContext>,
    ) -> Result<bool>;

    /// Authorize an installation's logical GOL authoring source. It cannot
    /// be used for storage reads. Unimplemented adapters deny by default.
    async fn authoring_source(
        &self,
        _user_id: &str,
        _tenant_id: &str,
        _installation: uuid::Uuid,
        _context: &QueryContext,
    ) -> Result<Option<String>> {
        Ok(None)
    }

    /// Invalidates cached contextual policy after tenant IAM changes.
    async fn invalidate_tenant_cache(&self, tenant_id: &str);
}

impl Permission {
    /// Returns the exact permission name from the SpiceDB schema contract.
    pub fn as_str(self) -> &'static str {
        match self {
            Permission::Use => "use",
            Permission::View => "view",
            Permission::Edit => "edit",
            Permission::Delete => "delete",
            Permission::Share => "share",
            Permission::Manage => "manage",
            Permission::Ingest => "ingest",
            Permission::Execute => "execute",
            Permission::Materialize => "materialize",
            Permission::Publish => "publish",
            Permission::CreateDocument => "create_document",
            Permission::CreateOntology => "create_ontology",
            Permission::CreatePipeline => "create_pipeline",
            Permission::CreateConversation => "create_conversation",
        }
    }
}

/// Gateway authorization service.
pub struct AuthService {
    uploads: Arc<dyn crate::application::ports::upload_journal::UploadJournal>,
    loth: Arc<LothEngine>,
    default_ctx: GaladrilAuthContext,
    policies: Arc<dyn IamStore>,
    policy_cache: RwLock<TenantPolicyCache>,
}

impl AuthService {
    /// Creates a new [`AuthService`].
    pub fn new(
        loth: Arc<LothEngine>,
        default_ctx: GaladrilAuthContext,
        policies: Arc<dyn IamStore>,
        uploads: Arc<
            dyn crate::application::ports::upload_journal::UploadJournal,
        >,
    ) -> Self {
        Self {
            uploads,
            loth,
            default_ctx,
            policies,
            // Gateway defaults to a 512 MiB container; bound retained source
            // bytes as well as tenant count to leave headroom for
            // Cedar ASTs and requests.
            policy_cache: RwLock::new(TenantPolicyCache::new(
                64,
                8 * 1024 * 1024,
            )),
        }
    }

    /// Commits a structural relationship before returning to the caller.
    pub async fn upsert_relationship(
        &self,
        resource_type: &str,
        resource_id: &str,
        relation: &str,
        subject_type: &str,
        subject_id: &str,
    ) -> Result<()> {
        let resource_id = canonical_spicedb_object_id(resource_id);
        let subject_id = canonical_spicedb_object_id(subject_id);
        self.loth
            .register_relation(
                resource_type,
                resource_id.as_ref(),
                relation,
                subject_type,
                subject_id.as_ref(),
            )
            .await
            .context("Failed to commit upsert tuple to SpiceDB")
    }

    /// Commits a structural relationship deletion before returning.
    pub async fn delete_relationship(
        &self,
        resource_type: &str,
        resource_id: &str,
        relation: &str,
        subject_type: &str,
        subject_id: &str,
    ) -> Result<()> {
        let resource_id = canonical_spicedb_object_id(resource_id);
        let subject_id = canonical_spicedb_object_id(subject_id);
        self.loth
            .revoke_relation(
                resource_type,
                resource_id.as_ref(),
                relation,
                subject_type,
                subject_id.as_ref(),
            )
            .await
            .context("Failed to commit delete tuple to SpiceDB")
    }

    /// Checks if `user_id` has `permission` for `resource_type:resource_id`.
    pub async fn is_authorized(
        &self,
        user_id: &str,
        tenant_id: &str,
        permission: Permission,
        resource_type: &str,
        resource_id: &str,
        _ctx: Option<&QueryContext>,
    ) -> Result<bool> {
        let rid = tenant_qualified_resource_id(
            tenant_id,
            resource_type,
            resource_id,
        )?;
        // The three SpiceDB tuples may become visible independently. Raw
        // access also requires the committed, audited release in PostgreSQL.
        if resource_type == "raw" &&
            permission == Permission::View &&
            !self.uploads.is_admitted(tenant_id, resource_id).await?
        {
            return Ok(false);
        }
        self.evaluate(
            user_id,
            tenant_id,
            permission,
            resource_type,
            rid.as_ref(),
            _ctx,
        )
        .await
    }

    /// Evaluate both structural and contextual restrictions on a qualified
    /// resource.
    async fn evaluate(
        &self,
        user_id: &str,
        tenant_id: &str,
        permission: Permission,
        resource_type: &str,
        qualified_id: &str,
        context: Option<&QueryContext>,
    ) -> Result<bool> {
        let rid = canonical_spicedb_object_id(qualified_id);

        let structural_result = resilient_structural_check(|| {
            self.loth
                .prepare_check(
                    user_id,
                    permission.as_str(),
                    resource_type,
                    rid.as_ref(),
                )
                .fully_consistent()
                .with_context(&self.default_ctx)
                .check()
        })
        .await;
        let structural = match structural_result {
            Ok(decision) => decision,
            Err(error) => {
                let code = match &error {
                    AuthError::SpiceDbStatus { status, .. }
                        if status.code() == tonic::Code::DeadlineExceeded =>
                    {
                        ErrorCode::DeadlineExceeded
                    },
                    AuthError::SpiceDbStatus { .. } => ErrorCode::Unavailable,
                    _ => ErrorCode::Internal,
                };
                authorization_error(code);
                return Err(error).context("Loth check_permission failed");
            },
        };
        let default_context = QueryContext::default();
        let contextual_decision = if structural {
            let policy = self.tenant_policy(tenant_id).await;
            if matches!(&policy, Ok(None)) {
                Ok(true)
            } else {
                self.apply_tenant_policy(
                    policy,
                    user_id,
                    tenant_id,
                    permission,
                    resource_type,
                    rid.as_ref(),
                    context.unwrap_or(&default_context),
                )
                .await
            }
        } else {
            Ok(false)
        };
        let decision = match contextual_decision {
            Ok(decision) => decision,
            Err(error) => {
                authorization_error(ErrorCode::Internal);
                return Err(error);
            },
        };
        emit_gateway_authorization_check(
            if decision {
                AuthorizationDecision::Allow
            } else {
                AuthorizationDecision::Deny
            },
            None,
            None,
        );
        Ok(decision)
    }

    /// Exempts verified tenant administrators without widening structural
    /// access.
    #[expect(
        clippy::too_many_arguments,
        reason = "authorization facts are passed explicitly at the trust boundary"
    )]
    async fn apply_tenant_policy(
        &self,
        policy: Result<Option<Arc<PolicySet>>>,
        user_id: &str,
        tenant_id: &str,
        permission: Permission,
        resource_type: &str,
        resource_id: &str,
        context: &QueryContext,
    ) -> Result<bool> {
        // Policy errors cannot prevent an administrator from repairing their
        // tenant.
        let administrator = self
            .loth
            .prepare_check(
                user_id,
                Permission::Manage.as_str(),
                "tenant",
                tenant_id,
            )
            .fully_consistent()
            .with_context(&self.default_ctx)
            .check()
            .await
            .context("Failed to verify tenant administrator exemption")?;
        if administrator {
            return Ok(true);
        }
        let Some(policy) = policy? else {
            return Ok(true);
        };
        let roles = self
            .policies
            .effective_role_names_for_user(tenant_id, user_id)
            .await?;
        evaluate_cedar(
            true,
            CedarIdentity {
                user_id,
                roles: &roles,
                administrator: false,
                hour_utc: i64::from(chrono::Utc::now().hour()),
            },
            &policy,
            permission.as_str(),
            resource_type,
            resource_id,
            context,
        )
    }

    /// Filters a list of resource IDs to only those authorized.
    ///
    /// Note: this performs N checks. For performance, prefer SpiceDB-native
    /// lookup (LothEngine::lookup_resources) where feasible.
    #[expect(
        dead_code,
        reason = "reserved for future SpiceDB lookup batching"
    )]
    pub async fn filter_authorized_resources(
        &self,
        user_id: &str,
        tenant_id: &str,
        permission: Permission,
        resource_type: &str,
        resource_ids: &[String],
    ) -> Result<Vec<String>> {
        let mut out = Vec::with_capacity(resource_ids.len());
        for rid in resource_ids {
            if self
                .is_authorized(
                    user_id,
                    tenant_id,
                    permission,
                    resource_type,
                    rid,
                    None,
                )
                .await?
            {
                out.push(rid.clone());
            }
        }
        Ok(out)
    }

    /// Evicts a tenant's compiled policies after an administrative update.
    pub async fn invalidate_tenant_cache(&self, tenant_id: &str) {
        match self.policy_cache.write() {
            Ok(mut cache) => cache.remove(tenant_id),
            Err(_) => tracing::error!(
                error.code = "tenant_policy_cache_poisoned",
                "Compiled tenant policy invalidation failed"
            ),
        }
    }

    /// Reads every revision authoritatively; only identical parsed policies
    /// are reused.
    async fn tenant_policy(
        &self,
        tenant_id: &str,
    ) -> Result<Option<Arc<PolicySet>>> {
        let source =
            self.policies.get_active_cedar_policies(tenant_id).await?;
        compiled_tenant_policy(&self.policy_cache, tenant_id, source)
    }
}

#[async_trait::async_trait]
impl Authorization for AuthService {
    /// Commits a canonical relationship upsert before returning.
    async fn upsert_relationship(
        &self,
        resource_type: &str,
        resource_id: &str,
        relation: &str,
        subject_type: &str,
        subject_id: &str,
    ) -> Result<()> {
        Self::upsert_relationship(
            self,
            resource_type,
            resource_id,
            relation,
            subject_type,
            subject_id,
        )
        .await
    }

    /// Commits a canonical relationship deletion before returning.
    async fn delete_relationship(
        &self,
        resource_type: &str,
        resource_id: &str,
        relation: &str,
        subject_type: &str,
        subject_id: &str,
    ) -> Result<()> {
        Self::delete_relationship(
            self,
            resource_type,
            resource_id,
            relation,
            subject_type,
            subject_id,
        )
        .await
    }

    /// Applies the concrete SpiceDB-then-Cedar authorization path.
    async fn is_authorized(
        &self,
        user_id: &str,
        tenant_id: &str,
        permission: Permission,
        resource_type: &str,
        resource_id: &str,
        context: Option<&QueryContext>,
    ) -> Result<bool> {
        Self::is_authorized(
            self,
            user_id,
            tenant_id,
            permission,
            resource_type,
            resource_id,
            context,
        )
        .await
    }

    async fn authoring_source(
        &self,
        user_id: &str,
        tenant_id: &str,
        installation: uuid::Uuid,
        context: &QueryContext,
    ) -> Result<Option<String>> {
        let tenant = validate_tenant_id(tenant_id)?;
        let source = format!("{tenant}/gol-authoring/{installation}");
        let allowed = self
            .evaluate(
                user_id,
                tenant,
                Permission::View,
                "raw",
                &source,
                Some(context),
            )
            .await?;
        Ok(allowed.then_some(source))
    }

    /// Evicts one tenant's parsed Cedar policy after mutation.
    async fn invalidate_tenant_cache(&self, tenant_id: &str) {
        Self::invalidate_tenant_cache(self, tenant_id).await;
    }
}

/// Validates Cedar syntax before a tenant administrator can persist it.
pub fn validate_cedar_policy(content: &str) -> Result<()> {
    content
        .parse::<PolicySet>()
        .map(|_| ())
        .map_err(|error| anyhow::anyhow!("Invalid Cedar policy: {error}"))
}

struct CachedPolicy {
    source: Arc<str>,
    policies: Arc<PolicySet>,
}

struct TenantPolicyCache {
    entries: HashMap<String, CachedPolicy>,
    insertion_order: VecDeque<String>,
    source_bytes: usize,
    max_entries: usize,
    max_source_bytes: usize,
}

impl TenantPolicyCache {
    fn new(max_entries: usize, max_source_bytes: usize) -> Self {
        Self {
            entries: HashMap::new(),
            insertion_order: VecDeque::new(),
            source_bytes: 0,
            max_entries,
            max_source_bytes,
        }
    }

    fn remove(&mut self, tenant_id: &str) {
        if let Some(previous) = self.entries.remove(tenant_id) {
            self.source_bytes -= previous.source.len();
            self.insertion_order.retain(|tenant| tenant != tenant_id);
        }
    }

    /// Eviction admits newly active tenants without retaining dormant inputs
    /// indefinitely.
    fn insert(
        &mut self,
        tenant_id: &str,
        source: String,
        policies: Arc<PolicySet>,
    ) {
        self.remove(tenant_id);
        if self.max_entries == 0 || source.len() > self.max_source_bytes {
            return;
        }
        while self.entries.len() >= self.max_entries ||
            self.source_bytes.saturating_add(source.len()) >
                self.max_source_bytes
        {
            let Some(oldest) = self.insertion_order.pop_front() else {
                return;
            };
            if let Some(previous) = self.entries.remove(&oldest) {
                self.source_bytes -= previous.source.len();
            }
        }
        self.source_bytes += source.len();
        self.insertion_order.push_back(tenant_id.to_owned());
        self.entries.insert(
            tenant_id.to_owned(),
            CachedPolicy {
                source: Arc::from(source),
                policies,
            },
        );
    }
}

/// Bounds compilation memory while preventing cross-replica stale allow
/// decisions.
fn compiled_tenant_policy(
    cache: &RwLock<TenantPolicyCache>,
    tenant_id: &str,
    source: Option<String>,
) -> Result<Option<Arc<PolicySet>>> {
    let Some(source) = source else {
        cache
            .write()
            .map_err(|_| anyhow::anyhow!("Cedar policy cache lock poisoned"))?
            .remove(tenant_id);
        return Ok(None);
    };
    anyhow::ensure!(
        source.len() <= 128 * 8193,
        "Active tenant policies exceed the evaluation budget"
    );
    if let Some(cached) = cache
        .read()
        .map_err(|_| anyhow::anyhow!("Cedar policy cache lock poisoned"))?
        .entries
        .get(tenant_id) &&
        cached.source.as_ref() == source
    {
        return Ok(Some(Arc::clone(&cached.policies)));
    }
    let policies = Arc::new(source.parse::<PolicySet>().map_err(|error| {
        anyhow::anyhow!("Cedar policy parse failed: {error}")
    })?);
    let mut cache = cache
        .write()
        .map_err(|_| anyhow::anyhow!("Cedar policy cache lock poisoned"))?;
    cache.insert(tenant_id, source, Arc::clone(&policies));
    Ok(Some(policies))
}

#[derive(Clone, Copy)]
struct CedarIdentity<'a> {
    user_id: &'a str,
    roles: &'a [String],
    administrator: bool,
    hour_utc: i64,
}

/// Preserves structural denial while keeping tenant policy recovery available.
fn evaluate_cedar(
    structural: bool,
    identity: CedarIdentity<'_>,
    policies: &PolicySet,
    action: &str,
    resource_type: &str,
    resource_id: &str,
    ctx: &QueryContext,
) -> Result<bool> {
    if !structural || identity.administrator {
        return Ok(structural);
    }
    let principal = cedar_uid("User", identity.user_id)?;
    let action = cedar_uid("Action", action)?;
    let resource = cedar_uid(resource_type, resource_id)?;
    let pairs =
        [
            (
                "roles".to_owned(),
                RestrictedExpression::new_set(identity.roles.iter().map(
                    |role| RestrictedExpression::new_string(role.clone()),
                )),
            ),
            (
                "is_structural_allowed".to_owned(),
                RestrictedExpression::new_bool(true),
            ),
            (
                "role".to_owned(),
                RestrictedExpression::new_string(
                    identity
                        .roles
                        .first()
                        .map(String::as_str)
                        .unwrap_or_default()
                        .to_owned(),
                ),
            ),
            (
                "region".to_owned(),
                RestrictedExpression::new_string(
                    ctx.region.as_deref().unwrap_or_default().to_owned(),
                ),
            ),
            (
                "internal_device".to_owned(),
                RestrictedExpression::new_bool(ctx.internal_device),
            ),
            (
                "hour_utc".to_owned(),
                RestrictedExpression::new_long(identity.hour_utc),
            ),
            (
                "entity_id".to_owned(),
                RestrictedExpression::new_string(
                    ctx.entity_id.as_deref().unwrap_or_default().to_owned(),
                ),
            ),
            (
                "modality".to_owned(),
                RestrictedExpression::new_string(
                    ctx.modality.as_deref().unwrap_or_default().to_owned(),
                ),
            ),
            (
                "state_type".to_owned(),
                RestrictedExpression::new_string(
                    ctx.state_type.as_deref().unwrap_or_default().to_owned(),
                ),
            ),
            (
                "gis_zone".to_owned(),
                RestrictedExpression::new_string(
                    ctx.gis_zone.as_deref().unwrap_or_default().to_owned(),
                ),
            ),
        ];
    let context = CedarRequestContext::from_pairs(pairs)
        .map_err(|error| anyhow::anyhow!("Cedar context rejected: {error}"))?;
    let request = Request::new(principal, action, resource, context, None)
        .map_err(|error| anyhow::anyhow!("Cedar request rejected: {error}"))?;
    let response = Authorizer::new().is_authorized(
        &request,
        policies,
        &Entities::empty(),
    );
    if response.diagnostics().errors().next().is_some() {
        tracing::warn!(
            event.name = "authorization.cedar.context_rejected",
            "tenant policy context could not be evaluated"
        );
        return Ok(false);
    }
    Ok(matches!(response.decision(), Decision::Allow))
}

#[cfg(test)]
fn contextual_allows(
    structural: bool,
    identity: CedarIdentity<'_>,
    policy: &str,
    action: &str,
    resource_type: &str,
    resource_id: &str,
    context: &QueryContext,
) -> Result<bool> {
    evaluate_cedar(
        structural,
        identity,
        &policy.parse::<PolicySet>()?,
        action,
        resource_type,
        resource_id,
        context,
    )
}

#[cfg(test)]
fn cedar_allows(
    policy: &str,
    user_id: &str,
    action: &str,
    resource_type: &str,
    resource_id: &str,
    context: &QueryContext,
) -> Result<bool> {
    let roles = context.role.iter().cloned().collect::<Vec<_>>();
    contextual_allows(
        true,
        CedarIdentity {
            user_id,
            roles: &roles,
            administrator: false,
            hour_utc: context.hour_utc,
        },
        policy,
        action,
        resource_type,
        resource_id,
        context,
    )
}

/// Builds a Cedar entity UID while rejecting invalid domain identifiers.
fn cedar_uid(kind: &str, id: &str) -> Result<EntityUid> {
    if !kind
        .chars()
        .all(|character| character.is_ascii_alphanumeric() || character == '_')
    {
        anyhow::bail!("Cedar entity type contains invalid characters");
    }
    let escaped_id = id.replace('\\', "\\\\").replace('"', "\\\"");
    format!(r#"{kind}::"{escaped_id}""#)
        .parse::<EntityUid>()
        .map_err(|error| anyhow::anyhow!("Cedar identifier rejected: {error}"))
}

/// Escapes arbitrary domain identifiers into SpiceDB's injective object-ID
/// alphabet.
pub(crate) fn canonical_spicedb_object_id(value: &str) -> Cow<'_, str> {
    const HEX: &[u8; 16] = b"0123456789ABCDEF";
    const fn supported(byte: u8) -> bool {
        byte.is_ascii_alphanumeric() ||
            matches!(byte, b'/' | b'_' | b'|' | b'-' | b'+')
    }

    if value.bytes().all(supported) {
        return Cow::Borrowed(value);
    }

    let mut encoded = String::with_capacity(value.len().saturating_mul(3));
    for byte in value.bytes() {
        if supported(byte) {
            encoded.push(char::from(byte));
            continue;
        }
        encoded.push('=');
        if let (Some(high), Some(low)) = (
            HEX.get(usize::from(byte >> 4)),
            HEX.get(usize::from(byte & 0x0f)),
        ) {
            encoded.push(char::from(*high));
            encoded.push(char::from(*low));
        }
    }
    Cow::Owned(encoded)
}

/// Qualifies a local resource ID exactly once with its trusted tenant.
fn tenant_qualified_resource_id<'a>(
    tenant_id: &str,
    resource_type: &str,
    resource_id: &'a str,
) -> Result<std::borrow::Cow<'a, str>> {
    let tenant = validate_tenant_id(tenant_id)?;
    let id = resource_id.trim();
    if id.is_empty() {
        anyhow::bail!("resource identifier is required");
    }
    if resource_type == "tenant" {
        if id != tenant {
            anyhow::bail!("tenant resource does not match security context");
        }
        return Ok(std::borrow::Cow::Borrowed(id));
    }
    let prefix = format!("{tenant}/");
    if id.starts_with(&prefix) {
        return Ok(std::borrow::Cow::Borrowed(id));
    }
    if id.contains('/') {
        anyhow::bail!("cross-tenant resource identifier rejected");
    }
    Ok(std::borrow::Cow::Owned(format!("{tenant}/{id}")))
}

#[cfg(test)]
mod tests {
    #[tokio::test]
    async fn structural_retry_returns_the_fresh_denial_after_transient_failure()
     {
        let attempts = std::cell::Cell::new(0);
        let decision = super::resilient_structural_check(|| {
            attempts.set(attempts.get() + 1);
            std::future::ready(if attempts.get() == 1 {
                Err(loth::types::AuthError::SpiceDbStatus {
                    operation: "check_permission",
                    status: tonic::Status::cancelled("private endpoint"),
                })
            } else {
                Ok(false)
            })
        })
        .await;
        assert!(matches!(decision, Ok(false)));
        assert_eq!(attempts.get(), 2);
    }

    #[tokio::test]
    async fn structural_retry_is_bounded_and_never_retries_permanent_failures()
    {
        for (code, expected) in [
            (tonic::Code::Cancelled, 3),
            (tonic::Code::Internal, 3),
            (tonic::Code::Unavailable, 3),
            (tonic::Code::DeadlineExceeded, 3),
            (tonic::Code::PermissionDenied, 1),
            (tonic::Code::InvalidArgument, 1),
        ] {
            let attempts = std::cell::Cell::new(0);
            let result = super::resilient_structural_check(|| {
                attempts.set(attempts.get() + 1);
                std::future::ready(Err::<bool, _>(
                    loth::types::AuthError::SpiceDbStatus {
                        operation: "check_permission",
                        status: tonic::Status::new(code, "private detail"),
                    },
                ))
            })
            .await;
            assert!(result.is_err());
            assert_eq!(attempts.get(), expected);
        }
    }
    use super::*;

    #[test]
    fn compiled_policies_follow_authoritative_revisions_and_clear_disabled_tenants()
    -> Result<()> {
        let cache = RwLock::new(TenantPolicyCache::new(64, 8 * 1024 * 1024));
        let allow = "permit(principal, action, resource);";
        let deny = "forbid(principal, action, resource);";
        let first =
            compiled_tenant_policy(&cache, "acme", Some(allow.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        let unchanged =
            compiled_tenant_policy(&cache, "acme", Some(allow.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        assert!(Arc::ptr_eq(&first, &unchanged));
        let changed =
            compiled_tenant_policy(&cache, "acme", Some(deny.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        assert!(!Arc::ptr_eq(&first, &changed));
        assert!(compiled_tenant_policy(&cache, "acme", None)?.is_none());
        assert!(
            cache
                .read()
                .map_err(|_| anyhow::anyhow!("Policy test lock poisoned"))?
                .entries
                .is_empty()
        );
        Ok(())
    }

    #[test]
    fn compiled_policy_cache_evicts_oldest_and_caches_newly_active_tenants()
    -> Result<()> {
        let source = "permit(principal, action, resource);";
        let cache = RwLock::new(TenantPolicyCache::new(2, source.len() * 4));
        let first =
            compiled_tenant_policy(&cache, "acme", Some(source.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        compiled_tenant_policy(&cache, "beta", Some(source.to_owned()))?;
        let reused =
            compiled_tenant_policy(&cache, "acme", Some(source.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        assert!(Arc::ptr_eq(&first, &reused));
        let newest =
            compiled_tenant_policy(&cache, "gamma", Some(source.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        let reused =
            compiled_tenant_policy(&cache, "gamma", Some(source.to_owned()))?
                .ok_or_else(|| anyhow::anyhow!("Missing policy"))?;
        assert!(Arc::ptr_eq(&newest, &reused));
        let cache = cache
            .read()
            .map_err(|_| anyhow::anyhow!("Policy test lock poisoned"))?;
        assert_eq!(cache.entries.len(), 2);
        assert!(!cache.entries.contains_key("acme"));
        assert!(cache.entries.contains_key("beta"));
        assert!(cache.entries.contains_key("gamma"));
        assert_eq!(cache.source_bytes, source.len() * 2);
        assert_eq!(cache.insertion_order.len(), cache.entries.len());
        Ok(())
    }

    #[test]
    fn compiled_policy_cache_enforces_aggregate_bytes_and_replacement_accounting()
    -> Result<()> {
        let source = "permit(principal, action, resource);";
        let cache = RwLock::new(TenantPolicyCache::new(8, source.len() * 2));
        for tenant in ["acme", "beta", "gamma"] {
            compiled_tenant_policy(&cache, tenant, Some(source.to_owned()))?;
        }
        {
            let cache = cache
                .read()
                .map_err(|_| anyhow::anyhow!("Policy test lock poisoned"))?;
            assert_eq!(cache.entries.len(), 2);
            assert!(!cache.entries.contains_key("acme"));
            assert_eq!(cache.source_bytes, source.len() * 2);
        }
        let changed = format!("{source} ");
        compiled_tenant_policy(&cache, "gamma", Some(changed.clone()))?;
        {
            let cache = cache
                .read()
                .map_err(|_| anyhow::anyhow!("Policy test lock poisoned"))?;
            assert_eq!(cache.entries.len(), 1);
            assert!(cache.entries.contains_key("gamma"));
            assert_eq!(cache.source_bytes, changed.len());
        }
        compiled_tenant_policy(&cache, "gamma", Some(source.to_owned()))?;
        compiled_tenant_policy(&cache, "delta", Some(source.to_owned()))?;
        compiled_tenant_policy(&cache, "gamma", None)?;
        let cache = cache
            .read()
            .map_err(|_| anyhow::anyhow!("Policy test lock poisoned"))?;
        assert_eq!(cache.entries.len(), 1);
        assert!(cache.entries.contains_key("delta"));
        assert_eq!(cache.source_bytes, source.len());
        assert_eq!(cache.insertion_order.len(), cache.entries.len());
        Ok(())
    }

    #[test]
    fn compiled_policy_cache_never_retains_an_entry_exceeding_its_budget()
    -> Result<()> {
        let source = "permit(principal, action, resource);";
        for (entries, bytes) in [(0, source.len()), (1, source.len() - 1)] {
            let cache = RwLock::new(TenantPolicyCache::new(entries, bytes));
            assert!(
                compiled_tenant_policy(
                    &cache,
                    "acme",
                    Some(source.to_owned())
                )?
                .is_some()
            );
            let cache = cache
                .read()
                .map_err(|_| anyhow::anyhow!("Policy test lock poisoned"))?;
            assert!(cache.entries.is_empty());
            assert!(cache.insertion_order.is_empty());
            assert_eq!(cache.source_bytes, 0);
        }
        Ok(())
    }

    #[test]
    fn administrator_exemption_never_grants_structurally_denied_access()
    -> Result<()> {
        let deny = "forbid(principal, action, resource);";
        let context = QueryContext::default();
        assert!(contextual_allows(
            true,
            CedarIdentity {
                user_id: "alice",
                roles: &[],
                administrator: true,
                hour_utc: 10
            },
            deny,
            "view",
            "document",
            "acme/report",
            &context
        )?);
        assert!(!contextual_allows(
            false,
            CedarIdentity {
                user_id: "alice",
                roles: &[],
                administrator: true,
                hour_utc: 10
            },
            deny,
            "view",
            "document",
            "acme/report",
            &context
        )?);
        assert!(!contextual_allows(
            true,
            CedarIdentity {
                user_id: "alice",
                roles: &[],
                administrator: false,
                hour_utc: 10
            },
            deny,
            "view",
            "document",
            "acme/report",
            &context
        )?);
        Ok(())
    }

    #[test]
    fn cedar_evaluation_errors_fail_closed_even_with_a_permit() -> Result<()> {
        let policy = "permit(principal, action, resource); forbid(principal, action, resource) when { context.unavailable };";
        assert!(!contextual_allows(
            true,
            CedarIdentity {
                user_id: "alice",
                roles: &[],
                administrator: false,
                hour_utc: 10
            },
            policy,
            "view",
            "document",
            "acme/report",
            &QueryContext::default()
        )?);
        Ok(())
    }

    #[test]
    fn cedar_roles_come_from_authoritative_memberships_instead_of_context_claim()
    -> Result<()> {
        let policy = "permit(principal, action, resource) when { context.roles.contains(\"analyst\") && context.role == \"analyst\" };";
        let context = QueryContext {
            role: Some("administrator".to_owned()),
            ..QueryContext::default()
        };
        assert!(contextual_allows(
            true,
            CedarIdentity {
                user_id: "alice",
                roles: &["analyst".to_owned()],
                administrator: false,
                hour_utc: 10
            },
            policy,
            "view",
            "document",
            "acme/report",
            &context
        )?);
        assert!(!contextual_allows(
            true,
            CedarIdentity {
                user_id: "alice",
                roles: &[],
                administrator: false,
                hour_utc: 10
            },
            policy,
            "view",
            "document",
            "acme/report",
            &context
        )?);
        Ok(())
    }

    #[test]
    fn resource_ids_are_tenant_qualified() -> Result<()> {
        assert_eq!(
            tenant_qualified_resource_id("t1", "document", "doc1")?,
            "t1/doc1"
        );
        assert!(
            tenant_qualified_resource_id("t1", "document", "t2/doc1").is_err()
        );
        assert!(tenant_qualified_resource_id("t1", "tenant", "t2").is_err());
        Ok(())
    }

    #[test]
    fn spicedb_ids_escape_only_unsupported_bytes_without_collisions() {
        assert_eq!(
            canonical_spicedb_object_id("tenant/raw/report.txt"),
            "tenant/raw/report=2Etxt"
        );
        assert_eq!(
            canonical_spicedb_object_id("tenant/raw/report=2Etxt"),
            "tenant/raw/report=3D2Etxt"
        );
        assert_eq!(
            canonical_spicedb_object_id("tenant/topic:record"),
            "tenant/topic=3Arecord"
        );
    }

    #[test]
    fn cedar_cannot_override_structural_denial_path() -> Result<()> {
        let policy = "permit(principal, action, resource);";
        validate_cedar_policy(policy)?;
        let ctx = QueryContext::default();
        assert!(cedar_allows(
            policy, "u1", "view", "document", "t1/d1", &ctx
        )?);
        // AuthService invokes Cedar only after `structural == true`.
        Ok(())
    }

    #[test]
    fn contextual_constraints_enforce_time_region_and_device() -> Result<()> {
        let policy = include_str!(
            "../../../../../schemas/spicedb/examples/contextual-constraints.cedar"
        );
        validate_cedar_policy(policy)?;
        let mut context = QueryContext {
            entity_id: Some("person2".to_owned()),
            role: Some("data_engineer".to_owned()),
            region: Some("Europe".to_owned()),
            internal_device: false,
            hour_utc: 10,
            ..QueryContext::default()
        };
        assert!(cedar_allows(
            policy,
            "engineer-1",
            "view",
            "entity_state",
            "tenant-1/person2",
            &context,
        )?);

        context.hour_utc = 20;
        assert!(!cedar_allows(
            policy,
            "engineer-1",
            "view",
            "entity_state",
            "tenant-1/person2",
            &context,
        )?);
        context.hour_utc = 10;
        context.entity_id = Some("person1".to_owned());
        assert!(!cedar_allows(
            policy,
            "engineer-1",
            "view",
            "entity_state",
            "tenant-1/person1",
            &context,
        )?);
        context.internal_device = true;
        assert!(cedar_allows(
            policy,
            "engineer-1",
            "view",
            "entity_state",
            "tenant-1/person1",
            &context,
        )?);
        Ok(())
    }

    #[test]
    fn background_policy_uses_live_time_even_if_the_journal_hour_is_stale()
    -> Result<()> {
        let facts = QueryContext {
            hour_utc: 16,
            ..Default::default()
        };
        for (start, end, live, allowed) in [
            (8, 17, 16, true),
            (8, 17, 17, false),
            (16, 18, 17, true),
            (0, 8, 23, false),
            (0, 8, 0, true),
        ] {
            let rule = format!(
                "permit(principal, action, resource) when {{ context.hour_utc >= {start} && context.hour_utc < {end} }};"
            );
            for structural in [false, true] {
                assert_eq!(
                    contextual_allows(
                        structural,
                        CedarIdentity {
                            user_id: "reader",
                            roles: &[],
                            administrator: false,
                            hour_utc: live,
                        },
                        &rule,
                        "execute",
                        "pipeline",
                        "observations",
                        &facts
                    )?,
                    structural && allowed
                );
            }
        }
        Ok(())
    }

    #[test]
    fn data_engineer_policy_has_exact_boundary_behavior() -> Result<()> {
        let policy = include_str!(
            "../../../../../schemas/spicedb/examples/contextual-constraints.cedar"
        );
        for (hour_utc, region, expected) in [
            (7, "Europe", false),
            (8, "Europe", true),
            (18, "Europe", true),
            (19, "Europe", false),
            (10, "North America", false),
        ] {
            let context = QueryContext {
                entity_id: Some("person2".to_owned()),
                role: Some("data_engineer".to_owned()),
                region: Some(region.to_owned()),
                hour_utc,
                ..QueryContext::default()
            };
            assert_eq!(
                cedar_allows(
                    policy,
                    "engineer-1",
                    "view",
                    "entity_state",
                    "tenant-1/person2",
                    &context,
                )?,
                expected
            );
        }
        Ok(())
    }

    #[test]
    fn person_one_device_rule_applies_to_every_role() -> Result<()> {
        let policy = include_str!(
            "../../../../../schemas/spicedb/examples/contextual-constraints.cedar"
        );
        for role in [None, Some("administrator"), Some("data_engineer")] {
            let context = QueryContext {
                entity_id: Some("person1".to_owned()),
                role: role.map(str::to_owned),
                region: Some("Europe".to_owned()),
                hour_utc: 10,
                internal_device: false,
                ..QueryContext::default()
            };
            assert!(!cedar_allows(
                policy,
                "user-1",
                "view",
                "entity_state",
                "tenant-1/person1",
                &context,
            )?);
        }
        Ok(())
    }
}
