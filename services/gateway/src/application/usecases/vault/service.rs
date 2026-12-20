mod credential;
mod injection;
mod models;
use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use galadril_registry::domain::frontend::VaultRequirement;
pub(crate) use models::ModelCredential;
use secrecy::zeroize::Zeroizing;
use secrecy::{ExposeSecret as _, SecretString};
use uuid::Uuid;

use super::envelope::{PrivateText, decode_private};
use super::keyring::Keyring;
use crate::application::ports::plugin_vault::{
    Address, Change, Commit, VaultStore,
};
use crate::domain::plugin_vault::{Handle, OwnerCommand, Scope};

/// Only host-defined HMAC inputs are accepted. Including the handle prevents
/// cross-slot correlation when an owner reuses the same key.
fn pseudonymize(
    address: &Address<'_>,
    handle: Handle,
    secret: PrivateText,
    identifier: SecretString,
) -> Result<String> {
    use ring::hmac;
    let bytes = decode_private(
        &base64::engine::general_purpose::STANDARD,
        secret.expose_secret(),
    )?;
    drop(secret);
    ensure!(bytes.len() >= 32, "Inadequate pseudonymization key");
    let key = hmac::Key::new(hmac::HMAC_SHA256, &bytes);
    drop(bytes);
    let mut mac = hmac::Context::with_key(&key);
    mac.update(b"galadril.plugin-vault.pseudonym.v1");
    mac.update(address.digest.as_bytes());
    mac.update(handle.reference.as_bytes());
    mac.update(identifier.expose_secret().as_bytes());
    drop(identifier);
    Ok(base64::engine::general_purpose::URL_SAFE_NO_PAD
        .encode(mac.sign().as_ref()))
}

pub(crate) struct Vault {
    store: Box<dyn VaultStore>,
    keys: Option<Keyring>,
}

/// Deliberately neither serializable nor printable.
pub(crate) struct Receipt {
    pub handle: Handle,
    pub output: Output,
}

pub(crate) enum Output {
    Opaque,
    Human(PrivateText),
    Pseudonym(String),
}

impl Vault {
    /// An absent keyring disables value operations without blocking erasure.
    ///
    /// # Errors
    /// Malformed configured keys abort startup.
    pub(crate) fn new(
        store: Box<dyn VaultStore>,
        keys: Option<Zeroizing<String>>,
    ) -> Result<Self> {
        Ok(Self {
            store,
            keys: keys.map(Keyring::parse).transpose()?,
        })
    }

    /// # Errors
    /// Fails on storage failure. Expiration checks remain effective
    /// independently.
    pub(crate) async fn cleanup(&self) -> Result<()> {
        self.store.cleanup().await
    }

    /// The caller resolves the exact live release for this authenticated
    /// owner. Erasure remains possible after uninstall without recovering
    /// any bytes.
    ///
    /// # Errors
    /// Rejects missing declarations, stale revisions, tampering and lost
    /// audit.
    #[tracing::instrument(skip_all)]
    pub(crate) async fn execute(
        &self,
        scope: &Scope<'_>,
        requirement: Option<&VaultRequirement>,
        command: OwnerCommand,
    ) -> Result<Receipt> {
        let digest = scope.digest()?;
        let address = Address {
            tenant: scope.tenant,
            digest: &digest,
        };
        let purpose = command.purpose();
        let requested = requirement.filter(|r| r.slot == scope.slot);
        if !command.erases() {
            command.check(requested.context("Unknown vault slot")?)?;
        }

        let (handle, change, output) = match command {
            OwnerCommand::Recover => {
                let handle = self.store.recover(&address).await?;
                return Ok(Receipt {
                    handle,
                    output: Output::Opaque,
                });
            },
            OwnerCommand::Delete(handle) => {
                (handle.next()?, Change::Delete, Output::Opaque)
            },
            OwnerCommand::Revoke(handle) => {
                (handle.next()?, Change::Revoke, Output::Opaque)
            },
            OwnerCommand::Create(value) => {
                let slot = requested.context("Missing vault slot")?;
                let handle = Handle {
                    reference: Uuid::new_v4(),
                    revision: 1,
                };
                let deadline = chrono::Utc::now().timestamp() +
                    i64::from(slot.retention_days) * 86400;
                let entry = self.keys()?.seal(
                    &address,
                    handle,
                    deadline,
                    value.expose_secret(),
                )?;
                (handle, Change::Insert(entry), Output::Opaque)
            },
            OwnerCommand::Update(previous, value) => {
                self.replace(&address, previous, Some(value)).await?
            },
            OwnerCommand::Rotate(previous) => {
                self.replace(&address, previous, None).await?
            },
            OwnerCommand::HumanRead(handle) => {
                let value = self.reveal(&address, handle).await?;
                (handle, Change::Disclose, Output::Human(value))
            },
            OwnerCommand::Pseudonymize(handle, identifier) => {
                let secret = self.reveal(&address, handle).await?;
                let alias =
                    pseudonymize(&address, handle, secret, identifier)?;
                (handle, Change::Disclose, Output::Pseudonym(alias))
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
        Ok(Receipt { handle, output })
    }

    /// Check the exact encrypted revision again without releasing any
    /// plaintext.
    ///
    /// # Errors
    /// Rejects a missing, superseded, revoked or expired entry.
    pub(crate) async fn check_handle(
        &self,
        scope: &Scope<'_>,
        handle: Handle,
    ) -> Result<()> {
        let digest = scope.digest()?;
        self.store
            .read(
                &Address {
                    tenant: scope.tenant,
                    digest: &digest,
                },
                handle,
            )
            .await?;
        Ok(())
    }

    fn keys(&self) -> Result<&Keyring> {
        self.keys.as_ref().context("Vault unavailable")
    }

    async fn reveal(
        &self,
        address: &Address<'_>,
        handle: Handle,
    ) -> Result<PrivateText> {
        let keys = self.keys()?;
        let entry = self.store.read(address, handle).await?;
        keys.open(address, handle, entry)
    }

    async fn replace(
        &self,
        address: &Address<'_>,
        previous: Handle,
        replacement: Option<SecretString>,
    ) -> Result<(Handle, Change, Output)> {
        let keys = self.keys()?;
        let entry = self.store.read(address, previous).await?;
        let deadline = entry.expires_at;
        let old = keys.open(address, previous, entry)?;
        let value = replacement.as_ref().map_or_else(
            || old.expose_secret(),
            secrecy::ExposeSecret::expose_secret,
        );
        let handle = previous.next()?;
        let entry = keys.seal(address, handle, deadline, value)?;
        Ok((handle, Change::Replace(entry), Output::Opaque))
    }
}
