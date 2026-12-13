//! Compiler-only disclosure. No owner command can select this operation.

use galadril_registry::domain::frontend::{VaultKind, VaultPurpose};

use super::*;

impl Vault {
    /// Check the slot before lookup and again at the actual disclosure.
    ///
    /// # Errors
    /// Denies credentials, service secrets and undeclared use.
    pub(crate) fn require_document_use(
        requirement: &VaultRequirement,
    ) -> Result<()> {
        ensure!(
            matches!(
                requirement.kind,
                VaultKind::Private | VaultKind::Restricted
            ) && requirement.purposes.contains(&VaultPurpose::DocumentInject),
            "Document binding unavailable"
        );
        Ok(())
    }

    /// Resolve one text field after live release, template and instance
    /// admission.
    ///
    /// # Errors
    /// Fails on a wrong purpose, stale handle, invalid ciphertext or lost
    /// audit.
    pub(crate) async fn document_field(
        &self,
        scope: &Scope<'_>,
        requirement: &VaultRequirement,
        handle: Handle,
    ) -> Result<PrivateText> {
        ensure!(requirement.slot == scope.slot, "Wrong document field");
        Self::require_document_use(requirement)?;
        let digest = scope.digest()?;
        let address = Address {
            tenant: scope.tenant,
            digest: &digest,
        };
        let text = self.reveal(&address, handle).await?;
        self.store
            .commit(
                &address,
                Commit {
                    handle,
                    purpose: VaultPurpose::DocumentInject,
                    change: Change::Disclose,
                },
            )
            .await?;
        Ok(text)
    }
}
