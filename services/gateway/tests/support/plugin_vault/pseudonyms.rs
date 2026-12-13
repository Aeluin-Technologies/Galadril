use anyhow::{Result, ensure};
use base64::Engine as _;
use galadril_registry::domain::frontend::{VaultKind, VaultPurpose};
use uuid::Uuid;

use super::super::Database;
use super::fixture::{fixture, scope, slot};
use crate::application::usecases::vault::Output;
use crate::domain::plugin_vault::{OwnerCommand, Scope};

pub(super) async fn pseudonyms(database: &Database) -> Result<()> {
    let vault = fixture(database, "first", true)?;
    let scope = scope();
    let mut slot = slot();
    slot.kind = VaultKind::Secret;
    slot.purposes.push(VaultPurpose::ServiceUse);
    let key = base64::engine::general_purpose::STANDARD.encode([9; 32]);
    let create = || OwnerCommand::Create(key.clone().into());
    let receipt = vault.execute(&scope, Some(&slot), create()).await?;
    let handle = receipt.handle;
    ensure!(
        vault
            .execute(&scope, Some(&slot), OwnerCommand::HumanRead(handle))
            .await
            .is_err()
    );
    let pseudonym =
        |id: &str| OwnerCommand::Pseudonymize(handle, id.to_owned().into());
    let alias = |output| match output {
        Output::Pseudonym(value) => Ok(value),
        _ => anyhow::bail!("Unexpected response"),
    };
    let first = alias(
        vault
            .execute(&scope, Some(&slot), pseudonym("alpha"))
            .await?
            .output,
    )?;
    ensure!(first.len() == 43 && first != key);
    let same = alias(
        vault
            .execute(&scope, Some(&slot), pseudonym("alpha"))
            .await?
            .output,
    )?;
    let other = alias(
        vault
            .execute(&scope, Some(&slot), pseudonym("beta"))
            .await?
            .output,
    )?;
    ensure!(first == same && first != other);
    let second = Scope {
        workspace: Uuid::new_v4(),
        ..scope
    };
    let other_handle =
        vault.execute(&second, Some(&slot), create()).await?.handle;
    let input =
        OwnerCommand::Pseudonymize(other_handle, "alpha".to_owned().into());
    let other_context =
        alias(vault.execute(&second, Some(&slot), input).await?.output)?;
    ensure!(first != other_context);
    slot.purposes.retain(|p| *p != VaultPurpose::ServiceUse);
    ensure!(
        vault
            .execute(&scope, Some(&slot), pseudonym("alpha"))
            .await
            .is_err()
    );
    vault
        .execute(&scope, None, OwnerCommand::Delete(handle))
        .await?;
    vault
        .execute(&second, None, OwnerCommand::Delete(other_handle))
        .await?;
    Ok(())
}
