//! Background mail work rechecks the live canonical identity before effects.

use std::collections::HashMap;
use std::sync::Arc;

use axum::Json;
use axum::extract::Extension;
use axum::http::{HeaderMap, StatusCode};
use chrono::Timelike as _;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::adapters::inbound::graphql::server::GatewayServices;
use crate::application::ports::email::EmailService;
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::identity::IdentityService;
use crate::application::usecases::pipelines::PipelineService;
use crate::application::usecases::uploads::{
    UploadDestination, UploadService,
};
use crate::domain::capabilities::CapabilityExecution;
use crate::domain::validate_tenant_id;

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

/// Tenant and user borrowed from a callback after live bridge authorization.
struct AuthorizedMailPrincipal<'a> {
    tenant: &'a str,
    user: &'a str,
}

struct MailCallbackAuthority<'a> {
    bridge: Option<&'a dyn EmailService>,
    identity: &'a IdentityService,
    authorization: &'a dyn Authorization,
}

#[derive(Serialize)]
struct MailboxPolicy {
    pipeline_id: String,
    revision_id: String,
    policy: Option<MailboxAction>,
}

#[derive(Serialize)]
struct MailboxAction {
    sender_account_id: String,
    mode: super::resource_policy::ActionMode,
    decision_required: bool,
}

impl<'a> From<&'a GatewayServices> for MailCallbackAuthority<'a> {
    fn from(services: &'a GatewayServices) -> Self {
        Self {
            bridge: services.utils.as_deref(),
            identity: &services.identity,
            authorization: services.authorization.as_ref(),
        }
    }
}

/// Rechecks the private bridge credential and the actor's current tenant
/// access.
async fn authorize_actor<'a>(
    bridge: Option<&dyn EmailService>,
    identity: &IdentityService,
    authorization: &dyn Authorization,
    headers: &HeaderMap,
    tenant: &'a str,
    user: &'a str,
) -> Result<AuthorizedMailPrincipal<'a>, (StatusCode, &'static str)> {
    const DENIED: (StatusCode, &str) =
        (StatusCode::FORBIDDEN, "Mail identity unavailable");

    let valid = bridge
        .zip(supplied_bridge_key(headers))
        .is_some_and(|(client, key)| client.authenticates(key));
    if !valid {
        return Err(DENIED);
    }

    let canonical = validate_tenant_id(tenant).map_err(|_| DENIED)?;
    // Keep the exact identifier accepted by the Utils Principal wire contract.
    if canonical != tenant ||
        user.is_empty() ||
        user.len() > 256 ||
        !user.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() ||
                matches!(byte, b'_' | b'@' | b'.' | b':' | b'-')
        })
    {
        return Err(DENIED);
    }

    identity
        .verify_user(canonical, user)
        .await
        .map_err(|_| DENIED)?;
    let permitted = authorization
        .is_authorized(
            user,
            canonical,
            Permission::View,
            "tenant",
            canonical,
            None,
        )
        .await
        .map_err(|_| DENIED)?;
    if !permitted {
        return Err(DENIED);
    }
    Ok(AuthorizedMailPrincipal {
        tenant: canonical,
        user,
    })
}

fn callback_query_context() -> QueryContext {
    QueryContext {
        hour_utc: i64::from(chrono::Utc::now().hour()),
        request_id: uuid::Uuid::new_v4().to_string(),
        ..Default::default()
    }
}

/// Returns mailbox policies or verifies a pinned, published pipeline revision.
///
/// Mailbox discovery rechecks the current publication after matching the
/// immutable definition. A replaced or retired revision is omitted.
///
/// # Errors
///
/// Denies requests without a canonical, active tenant principal or current
/// pipeline authority. Rejects malformed mailbox IDs and reports unavailable
/// policy dependencies.
pub async fn authorize(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(actor): Json<MailActor>,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    authorize_request(
        services.as_ref().into(),
        &services.pipelines,
        &headers,
        &actor,
    )
    .await
}

async fn authorize_request(
    authority: MailCallbackAuthority<'_>,
    pipelines: &PipelineService,
    headers: &HeaderMap,
    actor: &MailActor,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    let principal = authorize_actor(
        authority.bridge,
        authority.identity,
        authority.authorization,
        headers,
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
        let candidates = pipelines
            .list(principal.tenant, principal.user, &context, 100)
            .await
            .map_err(|_| {
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Mail pipelines unavailable",
                )
            })?;
        let catalog = pipelines
            .capabilities(principal.tenant, principal.user)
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
            let Some(revision) = candidate.published_revision_id else {
                continue;
            };
            if actor
                .revision_id
                .as_deref()
                .is_some_and(|pin| pin != revision)
            {
                continue;
            }
            if !authority
                .authorization
                .is_authorized(
                    principal.user,
                    principal.tenant,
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
            let pinned = pipelines
                .read(
                    principal.tenant,
                    principal.user,
                    &context,
                    &candidate.pipeline_id,
                    Some(&revision),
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
                    Some(MailboxAction {
                        sender_account_id: action.target.to_owned(),
                        mode: action.mode,
                        decision_required: action.decision_required,
                    })
                });
                policies.push(MailboxPolicy {
                    pipeline_id: candidate.pipeline_id,
                    revision_id: revision,
                    policy,
                });
            }
        }
        if actor.pipeline_id.is_some() && policies.len() > 1 {
            return Err((
                StatusCode::FORBIDDEN,
                "Deployed mailbox configuration unavailable",
            ));
        }
        if !policies.is_empty() {
            // Pinned reads give historical definitions. Check all selected
            // revisions against one fresh, tenant-scoped publication snapshot.
            let current = pipelines
                .list(principal.tenant, principal.user, &context, 100)
                .await
                .map_err(|_| {
                    (
                        StatusCode::SERVICE_UNAVAILABLE,
                        "Mail pipelines unavailable",
                    )
                })?;
            let published: HashMap<_, _> = current
                .into_iter()
                .filter_map(|pipeline| {
                    pipeline
                        .published_revision_id
                        .map(|revision| (pipeline.pipeline_id, revision))
                })
                .collect();
            policies.retain(|policy| {
                published.get(&policy.pipeline_id) == Some(&policy.revision_id)
            });
        }
        return Ok(Json(json!({"active":true,"pipelines":policies})));
    }
    match (&actor.pipeline_id, &actor.revision_id) {
        (Some(pipeline), Some(revision)) => {
            let context = callback_query_context();
            let definition = pipelines
                .read(
                    principal.tenant,
                    principal.user,
                    &context,
                    pipeline,
                    None,
                )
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

            let permitted = authority
                .authorization
                .is_authorized(
                    principal.user,
                    principal.tenant,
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
///
/// # Errors
///
/// Denies unavailable principals and rejected uploads. Returns a bad request
/// when the authorized callback supplies invalid operation fields.
pub async fn ingest(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(input): Json<IngestionRequest>,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    ingest_request(
        services.as_ref().into(),
        &services.uploads,
        &headers,
        &input,
    )
    .await
}

async fn ingest_request(
    authority: MailCallbackAuthority<'_>,
    uploads: &UploadService,
    headers: &HeaderMap,
    input: &IngestionRequest,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    let principal = authorize_actor(
        authority.bridge,
        authority.identity,
        authority.authorization,
        headers,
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
        MailIngestion::Stage => uploads
            .request_staging_upload(principal.tenant, principal.user, &context, Some("email"))
            .await
            .map(|staging| json!({"data":{"requestStagingUpload":{"uploadUrl":staging.upload_url,"stagingKey":staging.staging_key}}})),
        MailIngestion::Complete(destination) => uploads
            .complete_upload(principal.tenant, principal.user, "service:utils", &context, destination)
            .await
            .map(|key| json!({"data":{"completeUpload":key}})),
    };
    result.map(Json).map_err(|_| {
        tracing::warn!(event.name = "utils.ingestion.refused");
        (StatusCode::FORBIDDEN, "Mail ingestion unavailable")
    })
}

#[cfg(test)]
#[path = "utils_http_tests.rs"]
mod http_tests;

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
            .await
            .map(|principal| (principal.tenant, principal.user));
            assert_eq!(
                result,
                if allowed {
                    Ok((tenant, user))
                } else {
                    Err((StatusCode::FORBIDDEN, "Mail identity unavailable"))
                }
            );
        }
        Ok(())
    }

    #[tokio::test]
    async fn mail_callback_rejects_noncanonical_principals()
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
        headers.insert("x-utils-key", HeaderValue::from_str(&key)?);
        let identity = identity(true);
        let authorization =
            TestAuthorization::new(AuthorizationDecision::Allow);
        for (tenant, user, allowed) in [
            ("tenant", "service:user_name@fixture.example", true),
            ("", "user", false),
            ("tenant ", "user", false),
            ("tenant", "", false),
            ("tenant", "user name", false),
        ] {
            let result = authorize_actor(
                Some(&bridge),
                &identity,
                authorization.as_ref(),
                &headers,
                tenant,
                user,
            )
            .await;
            assert_eq!(result.is_ok(), allowed, "fixture {tenant:?}/{user:?}");
        }
        Ok(())
    }
}
