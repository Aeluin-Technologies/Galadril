//! Only a single successful use may commit for a signed request.
use anyhow::{Result, ensure};
use galadril_registry::domain::frontend::{VaultKind, VaultPurpose};
use uuid::Uuid;

use super::super::Database;
use super::fixture::{fixture, scope, slot};
use crate::application::usecases::vault::envelope;
use crate::domain::plugin_vault::OwnerCommand;

pub(super) async fn credential(database: &Database) -> Result<()> {
    let vault = fixture(database, "first", true)?;
    let scope = scope();
    let mut slot = slot();
    slot.kind = VaultKind::Credential;
    let handle = vault
        .execute(
            &scope,
            Some(&slot),
            OwnerCommand::Create("fixture".to_owned().into()),
        )
        .await?
        .handle;
    let request = Uuid::new_v4();
    let key = [7; 32];
    let body = b"signed request";
    ensure!(
        vault
            .use_credential(&scope, &slot, handle, request, &key, body)
            .await
            .is_err()
    );
    slot.purposes.push(VaultPurpose::ServiceUse);
    ensure!(
        vault
            .execute(&scope, Some(&slot), OwnerCommand::HumanRead(handle))
            .await
            .is_err()
    );
    let attempt =
        || vault.use_credential(&scope, &slot, handle, request, &key, body);
    let (a, b) = tokio::join!(attempt(), attempt());
    ensure!(a.is_ok() != b.is_ok());
    let sealed = a.or(b)?.deliver().await?;
    ensure!(
        envelope::open(&envelope::aes_key(&key)?, b"other", sealed.clone())
            .is_err()
    );
    ensure!(
        envelope::open(&envelope::aes_key(&key)?, body, sealed)?.as_slice() ==
            b"fixture"
    );
    let pending = vault
        .use_credential(&scope, &slot, handle, Uuid::new_v4(), &key, body)
        .await?;

    let rotated = vault
        .execute(&scope, Some(&slot), OwnerCommand::Rotate(handle))
        .await?
        .handle;
    ensure!(pending.deliver().await.is_err());
    ensure!(
        vault
            .use_credential(&scope, &slot, handle, Uuid::new_v4(), &key, body)
            .await
            .is_err()
    );
    let pending = vault
        .use_credential(&scope, &slot, rotated, Uuid::new_v4(), &key, body)
        .await?;
    vault
        .execute(&scope, None, OwnerCommand::Revoke(rotated))
        .await?;
    ensure!(pending.deliver().await.is_err());
    ensure!(
        vault
            .use_credential(&scope, &slot, rotated, Uuid::new_v4(), &key, body)
            .await
            .is_err()
    );
    Ok(())
}
