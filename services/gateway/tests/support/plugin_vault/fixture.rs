use anyhow::{Context, Result};
use base64::Engine as _;
use galadril_registry::domain::frontend::{
    VaultKind, VaultPurpose, VaultRequirement,
};
use secrecy::zeroize::Zeroizing;
use uuid::Uuid;

use super::super::{Database, PgVault};
use crate::application::usecases::vault::Vault;
use crate::domain::plugin_vault::Scope;

pub(super) fn fixture(
    db: &Database,
    active: &str,
    retain_old: bool,
) -> Result<Vault> {
    let encoded =
        |b| base64::engine::general_purpose::STANDARD.encode([b; 32]);
    let mut keys = serde_json::json!({"next":encoded(8)});
    if retain_old {
        keys.as_object_mut()
            .context("Expected keyring")?
            .insert("first".into(), encoded(7).into());
    }
    let config = serde_json::json!({"active":active,"keys":keys});
    Vault::new(
        Box::new(PgVault(db.clone())),
        Some(Zeroizing::new(config.to_string())),
    )
}

pub(super) fn slot() -> VaultRequirement {
    VaultRequirement {
        slot: "annotation".to_owned(),
        kind: VaultKind::Private,
        purposes: vec![
            VaultPurpose::Create,
            VaultPurpose::Update,
            VaultPurpose::HumanRead,
            VaultPurpose::Rotate,
        ],
        retention_days: 1,
    }
}

pub(super) fn scope() -> Scope<'static> {
    Scope {
        tenant: "tenant_a",
        owner: "alice",
        capability: "sample.note",
        version: "1.0",
        installation: Uuid::new_v4(),
        workspace: Uuid::new_v4(),
        resource: Uuid::new_v4(),
        slot: "annotation",
    }
}
