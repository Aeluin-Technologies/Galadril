//! Only a trusted workload can use an approved credential for authentication.

use galadril_registry::domain::frontend::{VaultKind, VaultPurpose};

use super::super::envelope;
use super::*;

/// Only a final live handle check can release the authenticated envelope.
pub(crate) struct PendingCredential<'a> {
    vault: &'a Vault,
    scope: &'a Scope<'a>,
    handle: Handle,
    message: Vec<u8>,
}

impl PendingCredential<'_> {
    /// # Errors
    /// Denies a rotation, revocation or expiry during resource re-admission.
    pub(crate) async fn deliver(self) -> Result<Vec<u8>> {
        self.vault.check_handle(self.scope, self.handle).await?;
        Ok(self.message)
    }
}

impl Vault {
    /// Resolve a live credential once for a workload-authenticated request.
    ///
    /// # Errors
    /// Denies undeclared use, stale handles, replay and lost audit.
    #[tracing::instrument(skip_all)]
    pub(crate) async fn use_credential<'a>(
        &'a self,
        scope: &'a Scope<'a>,
        requirement: &VaultRequirement,
        handle: Handle,
        request: Uuid,
        key: &[u8; 32],
        body: &[u8],
    ) -> Result<PendingCredential<'a>> {
        ensure!(
            requirement.slot == scope.slot &&
                requirement.kind == VaultKind::Credential &&
                requirement.purposes.contains(&VaultPurpose::ServiceUse) &&
                request.get_version_num() == 4 &&
                request.get_variant() == uuid::Variant::RFC4122,
            "Credential unavailable"
        );
        let digest = scope.digest()?;
        let address = Address {
            tenant: scope.tenant,
            digest: &digest,
        };
        let text = self.reveal(&address, handle).await?;
        let message = envelope::seal(
            &envelope::aes_key(key)?,
            body,
            text.expose_secret().as_bytes(),
        )?;
        drop(text);
        self.store
            .commit(
                &address,
                Commit {
                    handle,
                    purpose: VaultPurpose::ServiceUse,
                    change: Change::UseCredential(request),
                },
            )
            .await?;
        Ok(PendingCredential {
            vault: self,
            scope,
            handle,
            message,
        })
    }
}
