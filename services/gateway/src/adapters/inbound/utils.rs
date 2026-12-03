//! Background mail work rechecks the live canonical identity before effects.

use std::collections::HashMap;
use std::sync::Arc;

use axum::Json;
use axum::extract::Extension;
use axum::http::{HeaderMap, StatusCode};
use chrono::Timelike as _;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::adapters::inbound::graphql::server::GatewayServices;
use crate::application::ports::email::EmailService;
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::identity::IdentityService;
use crate::application::usecases::uploads::UploadDestination;
use crate::domain::capabilities::CapabilityExecution;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MailActor {
    tenant: String,
    user: String,
    #[serde(default)]
    pipeline_id: Option<String>,
    #[serde(default)]
    revision_id: Option<String>,
    #[serde(default)]
    account_id: Option<String>,
}

fn supplied_bridge_key(headers: &HeaderMap) -> Option<&str> {
    let mut values = headers.get_all("x-utils-key").iter();
    let value = values.next()?;
    if values.next().is_some() {
        return None;
    }
    value.to_str().ok()
}

/// Rechecks the private bridge credential and the actor's current tenant
/// access.
async fn authorize_actor(
    bridge: Option<&dyn EmailService>,
    identity: &IdentityService,
    authorization: &dyn Authorization,
    headers: &HeaderMap,
    tenant: &str,
    user: &str,
) -> Result<(), (StatusCode, &'static str)> {
    const DENIED: (StatusCode, &str) =
        (StatusCode::FORBIDDEN, "Mail identity unavailable");

    let valid = bridge
        .zip(supplied_bridge_key(headers))
        .is_some_and(|(client, key)| client.authenticates(key));
    if !valid || tenant.len() > 64 || user.len() > 256 {
        return Err(DENIED);
    }

    identity
        .verify_user(tenant, user)
        .await
        .map_err(|_| DENIED)?;
    let permitted = authorization
        .is_authorized(user, tenant, Permission::View, "tenant", tenant, None)
        .await
        .map_err(|_| DENIED)?;
    if !permitted {
        return Err(DENIED);
    }
    Ok(())
}

fn callback_query_context() -> QueryContext {
    QueryContext {
        hour_utc: i64::from(chrono::Utc::now().hour()),
        request_id: uuid::Uuid::new_v4().to_string(),
        ..Default::default()
    }
}

/// Returns mailbox policies or verifies a pinned, published pipeline revision.
pub async fn authorize(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(actor): Json<MailActor>,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    authorize_actor(
        services.utils.as_deref(),
        &services.identity,
        services.authorization.as_ref(),
        &headers,
        &actor.tenant,
        &actor.user,
    )
    .await?;

    if let Some(account) = &actor.account_id {
        if account.len() != 32 ||
            !account.bytes().all(|byte| byte.is_ascii_hexdigit())
        {
            return Err((StatusCode::BAD_REQUEST, "Invalid mailbox"));
        }
        let context = callback_query_context();
        let candidates = services
            .pipelines
            .list(&actor.tenant, &actor.user, &context, 100)
            .await
            .map_err(|_| {
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Mail pipelines unavailable",
                )
            })?;
        let catalog = services
            .pipelines
            .capabilities(&actor.tenant, &actor.user)
            .await
            .map_err(|_| {
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Pipeline capability inventory unavailable",
                )
            })?;
        let registered: HashMap<_, _> = catalog
            .capabilities
            .iter()
            .filter(|item| item.execution == CapabilityExecution::Registered)
            .map(|item| (item.id.as_str(), item))
            .collect();
        let resolve = |id: &str, version: Option<&str>| {
            let capability = registered.get(id).copied()?;
            version
                .is_none_or(|version| {
                    capability.plugin_version.as_deref() == Some(version)
                })
                .then_some(&capability.parameters_schema)
        };
        let mut policies = Vec::new();
        for candidate in candidates {
            if actor
                .pipeline_id
                .as_ref()
                .is_some_and(|id| id != &candidate.pipeline_id)
            {
                continue;
            }
            let Some(revision) = candidate.published_revision_id.as_deref()
            else {
                continue;
            };
            if actor
                .revision_id
                .as_deref()
                .is_some_and(|pin| pin != revision)
            {
                continue;
            }
            if !services
                .authorization
                .is_authorized(
                    &actor.user,
                    &actor.tenant,
                    Permission::Execute,
                    "pipeline",
                    &candidate.pipeline_id,
                    Some(&context),
                )
                .await
                .map_err(|_| {
                    (
                        StatusCode::SERVICE_UNAVAILABLE,
                        "Mail authorization unavailable",
                    )
                })?
            {
                continue;
            }
            let pinned = services
                .pipelines
                .read(
                    &actor.tenant,
                    &actor.user,
                    &context,
                    &candidate.pipeline_id,
                    Some(revision),
                )
                .await
                .map_err(|_| {
                    (
                        StatusCode::SERVICE_UNAVAILABLE,
                        "Mail pipeline unavailable",
                    )
                })?;
            if let Some(pinned) = pinned &&
                let Some(selection) = super::resource_policy::authorize(
                    &pinned.definition,
                    "mailbox",
                    account,
                    resolve,
                )
            {
                let policy = selection.action.and_then(|action| {
                    if action.target.len() != 32 ||
                        !action
                            .target
                            .bytes()
                            .all(|byte| byte.is_ascii_hexdigit())
                    {
                        return None;
                    }
                    Some(json!({
                        "sender_account_id": action.target,
                        "mode": action.mode,
                        "decision_required": action.decision_required,
                    }))
                });
                policies.push(json!({"pipeline_id":candidate.pipeline_id,"revision_id":revision,"policy":policy}));
            }
        }
        if actor.pipeline_id.is_some() && policies.len() > 1 {
            return Err((
                StatusCode::FORBIDDEN,
                "Deployed mailbox configuration unavailable",
            ));
        }
        return Ok(Json(json!({"active":true,"pipelines":policies})));
    }
    match (&actor.pipeline_id, &actor.revision_id) {
        (Some(pipeline), Some(revision)) => {
            let context = callback_query_context();
            let definition = services
                .pipelines
                .read(&actor.tenant, &actor.user, &context, pipeline, None)
                .await
                .map_err(|_| {
                    (StatusCode::FORBIDDEN, "Mail pipeline unavailable")
                })?;
            let published_revision =
                definition.as_ref().and_then(|definition| {
                    definition.published_revision_id.as_deref()
                });
            if published_revision != Some(revision.as_str()) {
                return Err((
                    StatusCode::FORBIDDEN,
                    "Mail pipeline unavailable",
                ));
            }

            let permitted = services
                .authorization
                .is_authorized(
                    &actor.user,
                    &actor.tenant,
                    Permission::Execute,
                    "pipeline",
                    pipeline,
                    Some(&context),
                )
                .await
                .map_err(|_| {
                    (StatusCode::FORBIDDEN, "Mail pipeline unavailable")
                })?;
            if !permitted {
                return Err((
                    StatusCode::FORBIDDEN,
                    "Mail pipeline unavailable",
                ));
            }
        },
        (None, None) => {},
        _ => return Err((StatusCode::FORBIDDEN, "Mail pipeline unavailable")),
    }
    Ok(Json(json!({"active": true})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IngestionRequest {
    tenant: String,
    user: String,
    operation: IngestionOperation,
    group: String,
    staging: Option<String>,
    name: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum IngestionOperation {
    Stage,
    Complete,
}

enum MailIngestion<'a> {
    Stage,
    Complete(UploadDestination<'a>),
}

impl IngestionRequest {
    // Validate after bridge authorization to keep input failures private.
    fn command(
        &self,
    ) -> Result<MailIngestion<'_>, (StatusCode, &'static str)> {
        match (
            &self.operation,
            self.staging.as_deref(),
            self.name.as_deref(),
        ) {
            (IngestionOperation::Stage, None, None) => {
                Ok(MailIngestion::Stage)
            },
            (
                IngestionOperation::Complete,
                Some(staging_key),
                Some(target_name),
            ) if staging_key.len() <= 2048 && target_name.len() <= 255 => {
                Ok(MailIngestion::Complete(UploadDestination {
                    staging_key,
                    target_name,
                    group_id: Some("email"),
                }))
            },
            _ => Err((
                StatusCode::BAD_REQUEST,
                "Invalid mail ingestion request",
            )),
        }
    }
}

/// Reuses public upload policy, ownership, audit and finalization for
/// background inputs.
pub async fn ingest(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(input): Json<IngestionRequest>,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    authorize_actor(
        services.utils.as_deref(),
        &services.identity,
        services.authorization.as_ref(),
        &headers,
        &input.tenant,
        &input.user,
    )
    .await?;

    if input.group != "email" {
        return Err((StatusCode::FORBIDDEN, "Mail ingestion unavailable"));
    }

    let command = input.command()?;
    let context = callback_query_context();
    let result = match command {
        MailIngestion::Stage => services
            .uploads
            .request_staging_upload(&input.tenant, &input.user, &context, Some("email"))
            .await
            .map(|staging| json!({"data":{"requestStagingUpload":{"uploadUrl":staging.upload_url,"stagingKey":staging.staging_key}}})),
        MailIngestion::Complete(destination) => services
            .uploads
            .complete_upload(&input.tenant, &input.user, "service:utils", &context, destination)
            .await
            .map(|key| json!({"data":{"completeUpload":key}})),
    };
    result.map(Json).map_err(|_| {
        tracing::warn!(event.name = "utils.ingestion.refused");
        (StatusCode::FORBIDDEN, "Mail ingestion unavailable")
    })
}

#[cfg(test)]
mod tests {
    use axum::http::HeaderValue;

    use super::{HeaderMap, StatusCode, authorize_actor, supplied_bridge_key};

    #[test]
    fn only_a_single_text_bridge_key_is_accepted() -> anyhow::Result<()> {
        let mut headers = HeaderMap::new();
        assert_eq!(supplied_bridge_key(&headers), None);

        headers.insert("x-utils-key", HeaderValue::from_static("fixture"));
        assert_eq!(supplied_bridge_key(&headers), Some("fixture"));

        headers.append("x-utils-key", HeaderValue::from_static("fixture"));
        assert_eq!(supplied_bridge_key(&headers), None);

        headers.remove("x-utils-key");
        headers.insert("x-utils-key", HeaderValue::from_bytes(&[0x80])?);
        assert_eq!(supplied_bridge_key(&headers), None);
        Ok(())
    }

    #[test]
    fn ingestion_commands_require_the_fields_for_the_requested_operation()
    -> anyhow::Result<()> {
        use super::{IngestionRequest, MailIngestion, json};

        for (fields, valid) in [
            (json!({"operation":"stage"}), true),
            (json!({"operation":"stage","name":"mail.eml"}), false),
            (json!({"operation":"complete","staging":"staged"}), false),
            (
                json!({"operation":"complete","staging":"staged","name":"mail.eml"}),
                true,
            ),
            (
                json!({"operation":"complete","staging":"x".repeat(2049),"name":"mail.eml"}),
                false,
            ),
            (
                json!({"operation":"complete","staging":"staged","name":"x".repeat(256)}),
                false,
            ),
        ] {
            let mut input =
                json!({"tenant":"tenant","user":"user","group":"email"});
            let (Some(input_fields), Some(command_fields)) =
                (input.as_object_mut(), fields.as_object())
            else {
                anyhow::bail!("Expected object fixtures");
            };
            input_fields.extend(command_fields.clone());

            let request: IngestionRequest = serde_json::from_value(input)?;
            let command = request.command();
            assert_eq!(command.is_ok(), valid);
            if let Ok(MailIngestion::Complete(destination)) = command {
                assert_eq!(destination.staging_key, "staged");
                assert_eq!(destination.target_name, "mail.eml");
                assert_eq!(destination.group_id, Some("email"));
            }
        }
        Ok(())
    }

    #[tokio::test]
    async fn mail_callback_requires_the_bridge_key_and_live_tenant_access()
    -> anyhow::Result<()> {
        use crate::adapters::outbound::utils::UtilsClient;
        use crate::application::test_support::{
            AuthorizationDecision, TestAuthorization, identity,
        };

        let key = "a".repeat(32);
        let bridge = UtilsClient::new(
            "http://127.0.0.1",
            secrecy::SecretString::from(key.clone()),
        )?;
        let mut headers = HeaderMap::new();
        let long_tenant = "t".repeat(65);
        let long_user = "u".repeat(257);
        let valid_key = key.as_str();
        let allowed_decision = AuthorizationDecision::Allow;
        for (credential, tenant, user, active, decision, allowed) in [
            ("bad", "tenant", "user", true, allowed_decision, false),
            (
                valid_key,
                long_tenant.as_str(),
                "user",
                true,
                allowed_decision,
                false,
            ),
            (
                valid_key,
                "tenant",
                long_user.as_str(),
                true,
                allowed_decision,
                false,
            ),
            (valid_key, "tenant", "user", false, allowed_decision, false),
            (
                valid_key,
                "tenant",
                "user",
                true,
                AuthorizationDecision::Deny,
                false,
            ),
            (
                valid_key,
                "tenant",
                "user",
                true,
                AuthorizationDecision::Fail,
                false,
            ),
            (valid_key, "tenant", "user", true, allowed_decision, true),
        ] {
            headers.insert("x-utils-key", HeaderValue::from_str(credential)?);
            let auth = TestAuthorization::new(decision);
            let identity = identity(active);
            let result = authorize_actor(
                Some(&bridge),
                &identity,
                auth.as_ref(),
                &headers,
                tenant,
                user,
            )
            .await;
            assert_eq!(
                result,
                if allowed {
                    Ok(())
                } else {
                    Err((StatusCode::FORBIDDEN, "Mail identity unavailable"))
                }
            );
        }
        Ok(())
    }
}
