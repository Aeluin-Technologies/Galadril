//! An opaque handle is a CAS precondition, never a capability.

use anyhow::{Context, Result, ensure};
use galadril_registry::domain::frontend::{
    VaultKind, VaultPurpose, VaultRequirement,
};
use secrecy::{ExposeSecret as _, SecretString};
use sha2::{Digest as _, Sha256};
use uuid::Uuid;

/// Complete namespace. Tenant and owner come from the verified session.
pub(crate) struct Scope<'a> {
    pub tenant: &'a str,
    pub owner: &'a str,
    pub capability: &'a str,
    pub version: &'a str,
    pub installation: Uuid,
    pub workspace: Uuid,
    pub resource: Uuid,
    pub slot: &'a str,
}

impl Scope<'_> {
    /// Canonical, length-delimited binding used for row isolation and AEAD.
    ///
    /// # Errors
    /// Rejects missing or unbounded coordinates.
    pub(crate) fn digest(&self) -> Result<String> {
        ensure!(
            !self.owner.is_empty() &&
                self.owner.len() <= 256 &&
                !self.installation.is_nil() &&
                !self.workspace.is_nil() &&
                !self.resource.is_nil() &&
                (1..=128).contains(&self.slot.len()),
            "Invalid vault scope"
        );
        let data = serde_json::to_vec(&(
            "galadril.plugin-vault.v1",
            self.tenant,
            self.owner,
            self.capability,
            self.version,
            self.installation.as_bytes(),
            self.workspace.as_bytes(),
            self.resource.as_bytes(),
            self.slot,
        ))?;
        Ok(format!("{:x}", Sha256::digest(data)))
    }
}

/// Public metadata identifying one immutable revision.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) struct Handle {
    pub reference: Uuid,
    pub revision: i64,
}

impl Handle {
    /// Parses only exact, positive opaque references.
    ///
    /// # Errors
    /// Rejects aliases and invalid revisions.
    pub(crate) fn parse(reference: &str, revision: i64) -> Result<Self> {
        let id = Uuid::parse_str(reference)?;
        ensure!(
            id.to_string() == reference &&
                id.get_version_num() == 4 &&
                id.get_variant() == uuid::Variant::RFC4122 &&
                revision > 0,
            "Invalid vault handle"
        );
        Ok(Self {
            reference: id,
            revision,
        })
    }

    /// # Errors
    /// Rejects revision counter exhaustion.
    pub(crate) fn next(self) -> Result<Self> {
        let revision = self
            .revision
            .checked_add(1)
            .context("Vault revision exhausted")?;
        Ok(Self { revision, ..self })
    }
}

/// A human command has no representation for plugin, model or transfer use.
pub(crate) enum OwnerCommand {
    Create(SecretString),
    Recover,
    Update(Handle, SecretString),
    HumanRead(Handle),
    Pseudonymize(Handle, SecretString),
    Rotate(Handle),
    Revoke(Handle),
    Delete(Handle),
}

impl OwnerCommand {
    pub(crate) fn purpose(&self) -> VaultPurpose {
        match self {
            Self::Create(_) | Self::Recover => VaultPurpose::Create,
            Self::Update(..) => VaultPurpose::Update,
            Self::HumanRead(_) => VaultPurpose::HumanRead,
            Self::Pseudonymize(..) => VaultPurpose::ServiceUse,
            Self::Rotate(_) => VaultPurpose::Rotate,
            Self::Revoke(_) => VaultPurpose::Revoke,
            Self::Delete(_) => VaultPurpose::Delete,
        }
    }

    pub(crate) fn validate_payload(&self) -> Result<()> {
        match self {
            Self::Create(value) | Self::Update(_, value) => ensure!(
                (1..=16384).contains(&value.expose_secret().len()),
                "Invalid vault value"
            ),
            Self::Pseudonymize(_, identifier) => ensure!(
                (1..=1024).contains(&identifier.expose_secret().len()),
                "Invalid pseudonymization request"
            ),
            _ => {},
        }
        Ok(())
    }

    /// # Errors
    /// Rejects undeclared effects. Credentials and secrets remain write-only
    /// even if a descriptor asks to reveal them.
    pub(crate) fn check(&self, requirement: &VaultRequirement) -> Result<()> {
        ensure!(
            self.erases() || requirement.purposes.contains(&self.purpose()),
            "Vault operation denied"
        );
        self.validate_payload()?;
        match self {
            Self::Pseudonymize(..) => {
                ensure!(
                    requirement.kind == VaultKind::Secret,
                    "Invalid pseudonymization request"
                );
            },
            Self::HumanRead(_) => {
                ensure!(
                    matches!(
                        requirement.kind,
                        VaultKind::Private | VaultKind::Restricted
                    ),
                    "Vault disclosure denied"
                );
            },
            _ => {},
        }
        Ok(())
    }

    pub(crate) fn erases(&self) -> bool {
        matches!(self, Self::Delete(_) | Self::Revoke(_))
    }
}
