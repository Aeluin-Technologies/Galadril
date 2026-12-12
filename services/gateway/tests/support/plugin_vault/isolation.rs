use anyhow::{Result, ensure};
use uuid::Uuid;

use super::fixture::slot;
use crate::application::usecases::vault::Vault;
use crate::domain::plugin_vault::{Handle, OwnerCommand, Scope};

pub(super) async fn check_scope(
    vault: &Vault,
    scope: &Scope<'_>,
    handle: Handle,
) -> Result<()> {
    for different in [
        Scope {
            tenant: "tenant_b",
            ..*scope
        },
        Scope {
            owner: "bob",
            ..*scope
        },
        Scope {
            capability: "other.note",
            ..*scope
        },
        Scope {
            version: "2.0",
            ..*scope
        },
        Scope {
            installation: Uuid::new_v4(),
            ..*scope
        },
        Scope {
            workspace: Uuid::new_v4(),
            ..*scope
        },
        Scope {
            resource: Uuid::new_v4(),
            ..*scope
        },
    ] {
        ensure!(
            vault
                .execute(
                    &different,
                    Some(&slot()),
                    OwnerCommand::HumanRead(handle)
                )
                .await
                .is_err()
        );
    }
    Ok(())
}
