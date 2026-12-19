//! No request can choose its tenant or invoke platform operations by role
//! alone.
use anyhow::{Context, Result, ensure};
use galadril_registry::domain::models::{
    Capability, ModelProfile, ProviderConnection,
};
use secrecy::SecretString;
use serde::Deserialize;
use serde_json::{Value, json};
use uuid::Uuid;

use super::super::{
    AuditAction, AuditTarget, ControlPlaneService, QueryContext,
};
use super::ModelService;
use crate::domain::models::CredentialScope;

// An explicit null in a rotation request must never select revocation.
fn supplied<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    input: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(input).map(Some)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CredentialCommand {
    pub platform: bool,
    connection: ProviderConnection,
    #[serde(default, deserialize_with = "supplied")]
    secret: Option<SecretString>,
    #[serde(default, deserialize_with = "supplied")]
    expected_revision: Option<i64>,
    #[serde(default, deserialize_with = "supplied")]
    expires_at: Option<i64>,
}

pub(crate) enum AdminAction {
    Read,
    Usage,
    Save(ModelProfile, Option<String>),
    Resolve(Capability, String),
    Probe(String),
    Discover(String),
    Credential(CredentialCommand),
}

impl ControlPlaneService {
    pub(crate) async fn administer_models(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        platform: bool,
        action: AdminAction,
    ) -> Result<Value> {
        self.require_tenant_admin(tenant, user, context).await?;
        let models = self.models()?;
        ensure!(
            !platform ||
                models
                    .owner
                    .as_ref()
                    .is_some_and(|(t, u)| t == tenant && u == user),
            "Platform owner required"
        );
        let _permit = models.capacity.try_acquire()?;
        let event = match &action {
            AdminAction::Save(..) => Some(AuditAction::UpdateModelProfile),
            AdminAction::Discover(_) | AdminAction::Probe(_) => {
                Some(AuditAction::TestModelConnection)
            },
            AdminAction::Credential(_) => {
                Some(AuditAction::ManageModelCredential)
            },
            AdminAction::Usage |
            AdminAction::Read |
            AdminAction::Resolve(..) => None,
        };
        let audit = if let Some(event) = event {
            Some(
                self.audit
                    .begin(
                        tenant,
                        user,
                        AuditTarget::new(
                            event,
                            "model_profile",
                            if platform { "platform" } else { "tenant" },
                        ),
                        context,
                    )
                    .await?,
            )
        } else {
            None
        };
        let result = models.admin(tenant, user, platform, action).await;
        if let Some(record) = audit {
            if result.is_ok() {
                record.succeeded().await?;
            } else {
                record.failed("model_operation_failed").await?;
            }
        }
        self.require_tenant_admin(tenant, user, context).await?;
        result
    }
}

impl ModelService {
    async fn admin(
        &self,
        tenant: &str,
        user: &str,
        platform: bool,
        action: AdminAction,
    ) -> Result<Value> {
        let owner = (!platform).then_some(tenant);
        let discover = matches!(&action, AdminAction::Discover(_));
        match action {
            AdminAction::Usage => {
                Ok(Value::Array(self.ledger.usage(tenant).await?))
            },
            AdminAction::Read => {
                Ok(serde_json::to_value(self.registry.profile(owner).await?)?)
            },
            AdminAction::Save(profile, expected) => Ok(serde_json::to_value(
                self.registry.save(owner, user, profile, expected).await?,
            )?),
            AdminAction::Resolve(capability, slot) => {
                let plan =
                    self.registry.resolve(tenant, capability, &slot).await?;
                Ok(serde_json::to_value(plan.execution)?)
            },
            AdminAction::Credential(command) => {
                ensure!(command.platform == platform, "Scope mismatch");
                let scope = CredentialScope::new(
                    tenant,
                    platform,
                    &command.connection,
                )?;
                let handle = self
                    .vault
                    .edit_model_credential(
                        &scope,
                        command.secret,
                        command.expected_revision,
                        command.expires_at,
                    )
                    .await?;
                Ok(
                    json!({"reference":handle.reference.to_string(),"revision":handle.revision}),
                )
            },
            AdminAction::Probe(id) | AdminAction::Discover(id) => {
                let view = self.registry.profile(owner).await?;
                let profile = view.profile.context("Absent model profile")?;
                let connection = profile.connection(&id)?;
                let scope =
                    CredentialScope::new(tenant, platform, connection)?;
                let grant = self
                    .vault
                    .open_model_credential(&scope, Uuid::new_v4())
                    .await?;
                let result = self
                    .transport
                    .probe(tenant, connection, &grant.value, discover)
                    .await?;
                self.vault
                    .check_model_credential(&scope, grant.handle)
                    .await?;
                ensure!(
                    self.registry.profile(owner).await?.revision ==
                        view.revision,
                    "Profile changed"
                );
                Ok(result)
            },
        }
    }
}
