//! Durable audit orchestration for sensitive control-plane operations.

use std::sync::Arc;

use anyhow::Result;
use serde_json::Value;
use uuid::Uuid;

use crate::application::ports::audit_store::{
    AuditEvent, AuditFilter, AuditOutcome, AuditStore, NewAuditEvent,
};
use crate::application::usecases::authorization::QueryContext;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
/// Canonical sensitive actions written to durable audit history.
pub enum AuditAction {
    CreateUser,
    CreateRole,
    AssignRoleToUser,
    UnassignRoleFromUser,
    SetCedarPolicy,
    ConversationalQuery,
    CreateConversation,
    UpdateConversation,
    DeleteConversation,
    CreateMessage,
    UpdateMessage,
    DeleteMessage,
    CreatePipeline,
    UpdatePipeline,
    DeletePipeline,
    PublishPipeline,
    UpdateUser,
    SetDirectoryLabel,
    DeleteUser,
    DeleteRole,
    ScribeDatabaseQuery,
    PublishOntology,
    SaveOntologyDraft,
    #[allow(
        dead_code,
        reason = "GOL authoring uses the draft-save audit action"
    )]
    AuthorOntology,
    DeleteOntology,
    #[allow(
        dead_code,
        reason = "GOL has no public source restoration operation"
    )]
    RestoreOntology,
    #[allow(
        dead_code,
        reason = "The current Registry binding path has no dedicated audit action"
    )]
    BindOntology,
    #[allow(
        dead_code,
        reason = "GOL retires the active generation as part of audited deletion"
    )]
    RetireOntology,
    RequestStagingUpload,
    CompleteUpload,
    SetDataDomainGrant,
    SetExecutableCapabilityActivation,
    ImportPluginArchive,
    SetRoleParent,
    SetResourceAccess,
    ConfigureSso,
    ConfigureRoleSync,
    ConfigureOrganization,
    SetPasskeyMfa,
    ResetPasskeys,
    SetPermissionImport,
    ImportPermissions,
    ProvisionOrganization,
}

impl AuditAction {
    /// Returns the stable persistence name used by audit consumers.
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::CreateUser => "create_user",
            Self::CreateRole => "create_role",
            Self::AssignRoleToUser => "assign_role_to_user",
            Self::UnassignRoleFromUser => "unassign_role_from_user",
            Self::SetCedarPolicy => "set_cedar_policy",
            Self::ConversationalQuery => "conversational_query",
            Self::CreateConversation => "create_conversation",
            Self::UpdateConversation => "update_conversation",
            Self::DeleteConversation => "delete_conversation",
            Self::CreateMessage => "create_message",
            Self::UpdateMessage => "update_message",
            Self::DeleteMessage => "delete_message",
            Self::CreatePipeline => "create_pipeline",
            Self::UpdatePipeline => "update_pipeline",
            Self::DeletePipeline => "delete_pipeline",
            Self::PublishPipeline => "publish_pipeline",
            Self::UpdateUser => "update_user",
            Self::SetDirectoryLabel => "set_directory_label",
            Self::DeleteUser => "delete_user",
            Self::DeleteRole => "delete_role",
            Self::ScribeDatabaseQuery => "scribe_database_query",
            Self::PublishOntology => "publish_ontology",
            Self::SaveOntologyDraft => "save_ontology_draft",
            Self::AuthorOntology => "author_ontology",
            Self::DeleteOntology => "delete_ontology",
            Self::RestoreOntology => "restore_ontology",
            Self::BindOntology => "bind_ontology",
            Self::RetireOntology => "retire_ontology",
            Self::RequestStagingUpload => "request_staging_upload",
            Self::CompleteUpload => "complete_upload",
            Self::SetDataDomainGrant => "set_data_domain_grant",
            Self::SetExecutableCapabilityActivation => {
                "set_executable_capability_activation"
            },
            Self::ImportPluginArchive => "import_plugin_archive",
            Self::SetRoleParent => "set_role_parent",
            Self::SetResourceAccess => "set_resource_access",
            Self::ConfigureSso => "configure_sso",
            Self::ConfigureRoleSync => "configure_role_sync",
            Self::ConfigureOrganization => "configure_organization",
            Self::SetPasskeyMfa => "set_passkey_mfa",
            Self::ResetPasskeys => "reset_passkeys",
            Self::SetPermissionImport => "set_permission_import",
            Self::ImportPermissions => "import_permissions",
            Self::ProvisionOrganization => "provision_organization",
        }
    }
}

/// Identifies the resource and immutable artifacts affected by an operation.
pub struct AuditTarget {
    action: AuditAction,
    resource_type: String,
    resource_id: String,
    revision_id: Option<String>,
    publication_id: Option<String>,
    details: Value,
}

impl AuditTarget {
    /// Creates a target without optional immutable provenance identifiers.
    pub fn new(
        action: AuditAction,
        resource_type: impl Into<String>,
        resource_id: impl Into<String>,
    ) -> Self {
        Self {
            action,
            resource_type: resource_type.into(),
            resource_id: resource_id.into(),
            revision_id: None,
            publication_id: None,
            details: Value::Object(serde_json::Map::new()),
        }
    }

    /// Associates an immutable revision identifier with every audit outcome.
    pub fn with_revision_id(mut self, revision_id: impl Into<String>) -> Self {
        self.revision_id = Some(revision_id.into());
        self
    }

    /// Associates an immutable publication identifier with every audit
    /// outcome.
    #[allow(
        dead_code,
        reason = "Production publication allocates its generation after audit begins"
    )]
    pub fn with_publication_id(
        mut self,
        publication_id: impl Into<String>,
    ) -> Self {
        self.publication_id = Some(publication_id.into());
        self
    }

    /// Attaches operation metadata. The caller supplies a bounded JSON object
    /// containing no sensitive values.
    pub fn with_details(mut self, details: Value) -> Self {
        self.details = details;
        self
    }
}

/// Persists paired attempted and terminal outcomes for sensitive operations.
pub struct AuditService {
    store: Arc<dyn AuditStore>,
}

impl AuditService {
    /// Creates an audit service over an append-only persistence port.
    pub fn new(store: Arc<dyn AuditStore>) -> Self {
        Self { store }
    }

    /// Persists the attempted outcome before returning an audit operation.
    /// The caller consumes the operation to persist its terminal outcome.
    ///
    /// # Errors
    ///
    /// Returns an error if the details are not a JSON object or the audit
    /// store cannot append the attempt in this tenant's scope.
    pub async fn begin(
        &self,
        tenant_id: &str,
        actor_id: &str,
        target: AuditTarget,
        context: &QueryContext,
    ) -> Result<AuditOperation> {
        if !target.details.is_object() {
            anyhow::bail!("Audit details must be a JSON object");
        }
        let mut operation = AuditOperation {
            store: Arc::clone(&self.store),
            event: NewAuditEvent {
                tenant_id: tenant_id.to_owned(),
                audit_id: String::new(),
                operation_id: Uuid::new_v4().simple().to_string(),
                actor_type: "user".to_owned(),
                actor_id: actor_id.to_owned(),
                action: target.action.as_str().to_owned(),
                resource_type: target.resource_type,
                resource_id: target.resource_id,
                outcome: AuditOutcome::Attempted,
                failure_kind: None,
                request_id: context.request_id.clone(),
                trace_id: context.trace_id.clone(),
                revision_id: target.revision_id,
                publication_id: target.publication_id,
                details: target.details,
            },
        };
        operation.record(AuditOutcome::Attempted, None).await?;
        Ok(operation)
    }

    /// Lists audit history within the store's tenant scope. The requested
    /// limit is clamped to `1..=100`.
    ///
    /// # Errors
    ///
    /// Returns an error if the store cannot query or decode the tenant's
    /// audit history.
    pub async fn list(
        &self,
        tenant_id: &str,
        filter: &AuditFilter,
        limit: usize,
    ) -> Result<Vec<AuditEvent>> {
        self.store
            .list(tenant_id, filter, limit.clamp(1, 100))
            .await
    }
}

/// Owns the correlation identity shared by one attempt and terminal outcome.
/// Terminal failures and denials take stable reason codes without caller data.
pub struct AuditOperation {
    store: Arc<dyn AuditStore>,
    event: NewAuditEvent,
}

impl AuditOperation {
    /// Replaces a provisional audit identifier with the committed native ID.
    pub fn with_revision_id(mut self, revision_id: impl Into<String>) -> Self {
        self.event.revision_id = Some(revision_id.into());
        self
    }

    /// Appends one immutable outcome and emits matching OTLP trace fields.
    async fn record(
        &mut self,
        outcome: AuditOutcome,
        failure_kind: Option<&str>,
    ) -> Result<()> {
        let event = &mut self.event;
        event.audit_id = Uuid::new_v4().simple().to_string();
        event.outcome = outcome;
        event.failure_kind = failure_kind.map(str::to_owned);

        self.store.append(event).await?;
        tracing::info!(
            event.name = "audit.event.persisted",
            tenant_id = event.tenant_id,
            operation_id = event.operation_id,
            actor_type = "user",
            actor_id = event.actor_id,
            action = event.action,
            resource_type = event.resource_type,
            resource_id = event.resource_id,
            outcome = outcome.as_str(),
            failure_kind,
            request_id = event.request_id,
            trace_id = event.trace_id.as_deref(),
            service = "gateway",
            "durable audit event persisted"
        );
        Ok(())
    }

    /// Persists successful completion of the operation.
    ///
    /// # Errors
    ///
    /// Returns an error if the audit store cannot append the terminal event.
    /// The domain operation may already have committed when this fails.
    pub async fn succeeded(mut self) -> Result<()> {
        self.record(AuditOutcome::Succeeded, None).await
    }

    /// Persists success with the exact revision confirmed by the operation.
    ///
    /// # Errors
    /// Returns an error if the terminal event cannot be appended after commit.
    pub async fn succeeded_with_revision_id(
        mut self,
        revision_id: String,
    ) -> Result<()> {
        self.event.revision_id = Some(revision_id);
        self.succeeded().await
    }

    /// Persists a dependency or domain failure without sensitive payloads.
    ///
    /// # Errors
    ///
    /// Returns an error if the audit store cannot append the failure event.
    pub async fn failed(mut self, failure_kind: &str) -> Result<()> {
        self.record(AuditOutcome::Failed, Some(failure_kind)).await
    }

    /// Persists a fail-closed identity or authorization denial.
    ///
    /// # Errors
    ///
    /// Returns an error if the audit store cannot append the denial event.
    pub async fn denied(mut self, failure_kind: &str) -> Result<()> {
        self.record(AuditOutcome::Denied, Some(failure_kind)).await
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use anyhow::anyhow;

    use super::*;

    #[derive(Default)]
    struct MemoryAuditStore {
        events: Mutex<Vec<NewAuditEvent>>,
    }

    #[async_trait::async_trait]
    impl AuditStore for MemoryAuditStore {
        async fn append(&self, event: &NewAuditEvent) -> Result<()> {
            self.events
                .lock()
                .map_err(|error| anyhow!("audit test lock poisoned: {error}"))?
                .push(event.clone());
            Ok(())
        }

        async fn list(
            &self,
            _tenant_id: &str,
            _filter: &AuditFilter,
            _limit: usize,
        ) -> Result<Vec<AuditEvent>> {
            Ok(Vec::new())
        }
    }

    #[test]
    fn audit_actions_use_canonical_domain_operation_names() {
        assert_eq!(AuditAction::CreateUser.as_str(), "create_user");
        assert_eq!(
            AuditAction::AssignRoleToUser.as_str(),
            "assign_role_to_user"
        );
        assert_eq!(
            AuditAction::ConversationalQuery.as_str(),
            "conversational_query"
        );
    }

    #[tokio::test]
    async fn operation_persists_attempt_and_terminal_outcome() -> Result<()> {
        let store = Arc::new(MemoryAuditStore::default());
        let service = AuditService::new(store.clone());
        let context = QueryContext {
            request_id: "request-1".to_owned(),
            trace_id: Some("0123456789abcdef0123456789abcdef".to_owned()),
            ..QueryContext::default()
        };

        service
            .begin(
                "tenant-1",
                "user-1",
                AuditTarget::new(AuditAction::CreateUser, "user", "user-2"),
                &context,
            )
            .await?
            .succeeded()
            .await?;

        let events = store
            .events
            .lock()
            .map_err(|error| anyhow!("audit test lock poisoned: {error}"))?;
        assert_eq!(events.len(), 2);
        let attempted =
            events.first().ok_or_else(|| anyhow!("missing attempt"))?;
        let succeeded =
            events.get(1).ok_or_else(|| anyhow!("missing terminal"))?;
        assert_eq!(attempted.outcome, AuditOutcome::Attempted);
        assert_eq!(succeeded.outcome, AuditOutcome::Succeeded);
        assert_eq!(attempted.operation_id, succeeded.operation_id);
        assert_ne!(attempted.audit_id, succeeded.audit_id);
        assert_eq!(succeeded.request_id, "request-1");
        assert_eq!(succeeded.details, serde_json::json!({}));
        Ok(())
    }

    #[tokio::test]
    async fn operation_preserves_non_sensitive_assignment_details()
    -> Result<()> {
        let store = Arc::new(MemoryAuditStore::default());
        let service = AuditService::new(store.clone());
        let context = QueryContext {
            request_id: "request-2".to_owned(),
            ..QueryContext::default()
        };
        let details = serde_json::json!({
            "user_id": "user-2",
            "role_name": "analyst",
        });
        service
            .begin(
                "tenant-1",
                "admin-1",
                AuditTarget::new(
                    AuditAction::AssignRoleToUser,
                    "role_assignment",
                    "user-2",
                )
                .with_revision_id("revision-7")
                .with_publication_id("publication-3")
                .with_details(details.clone()),
                &context,
            )
            .await?
            .succeeded()
            .await?;

        let events = store
            .events
            .lock()
            .map_err(|error| anyhow!("audit test lock poisoned: {error}"))?;
        assert!(events.iter().all(|event| event.details == details));
        assert!(events.iter().all(|event| {
            event.revision_id.as_deref() == Some("revision-7") &&
                event.publication_id.as_deref() == Some("publication-3")
        }));
        Ok(())
    }
}
