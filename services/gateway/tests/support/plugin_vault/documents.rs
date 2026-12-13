//! Exercise the real audited vault disclosure and revision guard.

use anyhow::{Result, ensure};
use galadril_registry::domain::frontend::{VaultKind, VaultPurpose};
use secrecy::ExposeSecret as _;

use super::super::Database;
use super::fixture::{fixture, scope, slot};
use crate::domain::plugin_vault::OwnerCommand;

pub(super) async fn documents(database: &Database) -> Result<()> {
    let vault = fixture(database, "first", true)?;
    let scope = scope();
    let mut slot = slot();
    let handle = vault
        .execute(
            &scope,
            Some(&slot),
            OwnerCommand::Create("fixture".to_owned().into()),
        )
        .await?
        .handle;
    ensure!(vault.document_field(&scope, &slot, handle).await.is_err());
    slot.purposes = vec![VaultPurpose::DocumentInject];
    for kind in [VaultKind::Credential, VaultKind::Secret] {
        slot.kind = kind;
        ensure!(vault.document_field(&scope, &slot, handle).await.is_err());
    }
    slot.kind = VaultKind::Private;
    ensure!(
        vault
            .execute(&scope, Some(&slot), OwnerCommand::HumanRead(handle))
            .await
            .is_err()
    );
    let field = vault.document_field(&scope, &slot, handle).await?;
    ensure!(field.expose_secret() == "fixture");
    vault
        .execute(&scope, None, OwnerCommand::Revoke(handle))
        .await?;
    ensure!(vault.document_field(&scope, &slot, handle).await.is_err());
    Ok(())
}
