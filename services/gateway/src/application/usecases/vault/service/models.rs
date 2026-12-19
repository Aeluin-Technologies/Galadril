//! Provider credential lifecycle under the same CAS, audit and RLS boundary.
use galadril_registry::domain::frontend::VaultPurpose;
use secrecy::SecretString;

use super::*;
use crate::domain::models::CredentialScope;

/// Host-only authentication material. No serialization or debug formatting.
pub(crate) struct ModelCredential {
    pub handle: Handle,
    pub value: PrivateText,
}

fn address(scope: &CredentialScope) -> Address<'_> {
    Address {
        tenant: &scope.tenant,
        digest: &scope.digest,
    }
}

impl Vault {
    /// # Errors
    /// Every mutation is fenced by the live handle, expiry and durable audit.
    pub(crate) async fn edit_model_credential(
        &self,
        scope: &CredentialScope,
        secret: Option<SecretString>,
        expected: Option<i64>,
        expires_at: Option<i64>,
    ) -> Result<Handle> {
        let address = address(scope);
        if let Some(value) = &secret {
            ensure!(
                (1..=16_384).contains(&value.expose_secret().len()),
                "Invalid credential"
            );
        }
        let mut handle = scope.initial;
        if let Some(revision) = expected {
            ensure!(
                revision > 0 && expires_at.is_none(),
                "Invalid credential revision"
            );
            handle.revision = revision;
        }
        let (handle, purpose, change) = match (secret, expected) {
            (None, None) => {
                ensure!(expires_at.is_none(), "Unexpected expiry");
                let current = self.store.recover(&address).await?;
                self.check_model_credential(scope, current).await?;
                return Ok(current);
            },
            (None, Some(_)) => {
                (handle.next()?, VaultPurpose::Revoke, Change::Revoke)
            },
            (Some(value), None) => {
                let expiry = expires_at.unwrap_or(i64::MAX);
                ensure!(
                    expiry > chrono::Utc::now().timestamp(),
                    "Credential expired"
                );
                let sealed = self.keys()?.seal(
                    &address,
                    handle,
                    expiry,
                    value.expose_secret(),
                )?;
                (handle, VaultPurpose::Create, Change::Insert(sealed))
            },
            (Some(value), Some(_)) => {
                let (next, change, _) =
                    self.replace(&address, handle, Some(value)).await?;
                (next, VaultPurpose::Rotate, change)
            },
        };
        self.store
            .commit(
                &address,
                Commit {
                    handle,
                    purpose,
                    change,
                },
            )
            .await?;
        Ok(handle)
    }

    /// # Errors
    /// Refuses revoked, expired, changed, foreign or damaged envelopes.
    pub(crate) async fn open_model_credential(
        &self,
        scope: &CredentialScope,
        request: Uuid,
    ) -> Result<ModelCredential> {
        let address = address(scope);
        let handle = self.store.recover(&address).await?;
        ensure!(
            handle.reference == scope.initial.reference,
            "Credential mismatch"
        );
        let value = self.reveal(&address, handle).await?;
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
        Ok(ModelCredential { handle, value })
    }

    /// # Errors
    /// Refuses result delivery following rotation, expiry or revocation.
    pub(crate) async fn check_model_credential(
        &self,
        scope: &CredentialScope,
        handle: Handle,
    ) -> Result<()> {
        ensure!(
            handle.reference == scope.initial.reference,
            "Credential mismatch"
        );
        self.store.read(&address(scope), handle).await?;
        Ok(())
    }
}
