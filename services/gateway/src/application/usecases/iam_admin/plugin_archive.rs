//! Authorize and audit quarantine submissions.

use super::IamAdminService;
use crate::application::ports::plugin_archive::{
    PluginArchive, PluginArchiveError, PluginArchiveReceipt,
};
use crate::application::usecases::audit::{AuditAction, AuditTarget};
use crate::application::usecases::authorization::{Permission, QueryContext};

impl IamAdminService {
    /// Lists quarantined archive receipts for an active tenant manager only.
    pub(crate) async fn pending_plugin_archives(
        &self,
        tenant: &str,
        actor: &str,
        context: &QueryContext,
    ) -> Result<Vec<PluginArchiveReceipt>, PluginArchiveError> {
        if !self.can_import_plugin(tenant, actor, context).await? {
            return Ok(Vec::new());
        }
        let registry = self
            .plugin_archive
            .as_ref()
            .ok_or(PluginArchiveError::Unavailable)?;
        registry.pending(tenant).await
    }

    /// Returns the active actor's tenant administration permission.
    pub(crate) async fn can_import_plugin(
        &self,
        tenant: &str,
        actor: &str,
        context: &QueryContext,
    ) -> Result<bool, PluginArchiveError> {
        if self.identity.verify_user(tenant, actor).await.is_err() {
            return Ok(false);
        }
        self.auth
            .is_authorized(
                actor,
                tenant,
                Permission::Manage,
                "tenant",
                tenant,
                Some(context),
            )
            .await
            .map_err(|_| PluginArchiveError::Unavailable)
    }

    /// Places a declarative package in Registry quarantine after
    /// authorization.
    pub(crate) async fn import_plugin_archive(
        &self,
        tenant: &str,
        actor: &str,
        context: &QueryContext,
        encoded: &str,
    ) -> Result<PluginArchiveReceipt, PluginArchiveError> {
        let target = AuditTarget::new(
            AuditAction::ImportPluginArchive,
            "plugin_archive",
            "quarantine",
        );
        let operation = self
            .audit
            .begin(tenant, actor, target, context)
            .await
            .map_err(|_| PluginArchiveError::Unavailable)?;
        let result = async {
            if !self.can_import_plugin(tenant, actor, context).await? {
                return Err(PluginArchiveError::Denied);
            }
            let archive = PluginArchive::decode(encoded)?;
            let registry = self
                .plugin_archive
                .as_ref()
                .ok_or(PluginArchiveError::Unavailable)?;
            registry.quarantine(tenant, actor, archive).await
        }
        .await;
        match result {
            Ok(receipt) => {
                operation
                    .succeeded_with_revision_id(receipt.sha256.clone())
                    .await
                    .map_err(|_| PluginArchiveError::Unavailable)?;
                Ok(receipt)
            },
            Err(PluginArchiveError::Denied) => {
                operation
                    .denied("archive_permission_denied")
                    .await
                    .map_err(|_| PluginArchiveError::Unavailable)?;
                Err(PluginArchiveError::Denied)
            },
            Err(error) => {
                operation
                    .failed(match error {
                        PluginArchiveError::Invalid => "archive_rejected",
                        PluginArchiveError::Quota => "archive_quota_reached",
                        PluginArchiveError::Denied => {
                            "archive_permission_denied"
                        },
                        PluginArchiveError::Unavailable => {
                            "quarantine_unavailable"
                        },
                    })
                    .await
                    .map_err(|_| PluginArchiveError::Unavailable)?;
                Err(error)
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;
    use std::sync::atomic::{AtomicUsize, Ordering};

    use anyhow::{Result, anyhow};

    use super::*;
    use crate::application::ports::audit_store::AuditOutcome;
    use crate::application::ports::plugin_archive::PluginArchiveQuarantine;
    use crate::application::test_support::{
        AuthorizationDecision, TestAuthorization, audit, identity,
    };
    use crate::application::usecases::iam_admin::tests::MemoryIamStore;

    #[derive(Default)]
    struct Quarantine {
        imports: AtomicUsize,
        inventories: AtomicUsize,
    }

    #[async_trait::async_trait]
    impl PluginArchiveQuarantine for Quarantine {
        async fn pending(
            &self,
            tenant: &str,
        ) -> Result<Vec<PluginArchiveReceipt>, PluginArchiveError> {
            assert_eq!(tenant, "tenant");
            self.inventories.fetch_add(1, Ordering::SeqCst);
            Ok(vec![PluginArchiveReceipt::from_registry(
                "fixture".into(),
                "1.0".into(),
                "a".repeat(64),
            )?])
        }

        async fn quarantine(
            &self,
            tenant: &str,
            actor: &str,
            archive: PluginArchive,
        ) -> Result<PluginArchiveReceipt, PluginArchiveError> {
            assert_eq!((tenant, actor), ("tenant", "user"));
            self.imports.fetch_add(1, Ordering::SeqCst);
            let digest = archive.sha256();
            PluginArchiveReceipt::confirm(
                "fixture".into(),
                "1.0.0".into(),
                digest.clone(),
                &digest,
            )
        }
    }

    #[tokio::test]
    async fn archive_import_rechecks_management_and_audits_without_payload()
    -> Result<()> {
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        let (audit, evidence) = audit();
        let quarantine = Arc::new(Quarantine::default());
        let service = IamAdminService::new(
            Arc::new(MemoryIamStore::default()),
            identity(true),
            Arc::clone(&auth) as _,
            audit,
        )
        .with_plugin_archive(Arc::clone(&quarantine) as _);
        let context = QueryContext::default();
        let can_import =
            || service.can_import_plugin("tenant", "user", &context);
        assert!(matches!(can_import().await, Ok(true)));
        auth.denied_permissions
            .lock()
            .map_err(|_| anyhow!("test lock"))?
            .push(Permission::Manage);
        assert!(matches!(can_import().await, Ok(false)));
        let import = |archive: &'static str| {
            service.import_plugin_archive("tenant", "user", &context, archive)
        };
        assert!(matches!(
            import("not an archive").await,
            Err(PluginArchiveError::Denied)
        ));
        assert_eq!(quarantine.imports.load(Ordering::SeqCst), 0);
        auth.denied_permissions
            .lock()
            .map_err(|_| anyhow!("test lock"))?
            .clear();
        assert!(matches!(
            import("not an archive").await,
            Err(PluginArchiveError::Invalid)
        ));
        assert_eq!(quarantine.imports.load(Ordering::SeqCst), 0);
        assert!(import("UEsDBA==").await.is_ok());
        assert_eq!(quarantine.imports.load(Ordering::SeqCst), 1);
        let events = evidence
            .events
            .lock()
            .map_err(|_| anyhow!("audit fixture poisoned"))?;
        assert_eq!(
            events.iter().map(|event| event.outcome).collect::<Vec<_>>(),
            [
                AuditOutcome::Attempted,
                AuditOutcome::Denied,
                AuditOutcome::Attempted,
                AuditOutcome::Failed,
                AuditOutcome::Attempted,
                AuditOutcome::Succeeded,
            ]
        );
        assert!(
            events.iter().all(
                |event| event.action == "import_plugin_archive" &&
                    event.resource_id == "quarantine" &&
                    event.details == serde_json::json!({})
            )
        );
        Ok(())
    }

    #[tokio::test]
    async fn archive_inventory_does_not_query_registry_after_management_revocation()
    -> Result<()> {
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        let (audit, _) = audit();
        let quarantine = Arc::new(Quarantine::default());
        let service = IamAdminService::new(
            Arc::new(MemoryIamStore::default()),
            identity(true),
            Arc::clone(&auth) as _,
            audit,
        )
        .with_plugin_archive(Arc::clone(&quarantine) as _);
        let context = QueryContext::default();
        let pending =
            || service.pending_plugin_archives("tenant", "user", &context);
        assert!(
            matches!(pending().await, Ok(receipts) if receipts.len() == 1)
        );
        auth.denied_permissions
            .lock()
            .map_err(|_| anyhow!("test lock"))?
            .push(Permission::Manage);
        assert!(
            matches!(pending().await, Ok(receipts) if receipts.is_empty())
        );
        assert_eq!(quarantine.inventories.load(Ordering::SeqCst), 1);
        assert_eq!(quarantine.imports.load(Ordering::SeqCst), 0);
        Ok(())
    }
}
