//! Background extension work rechecks the live canonical identity before
//! effects.

pub(crate) mod credential;

use std::collections::HashMap;
use std::sync::Arc;

use axum::Json;
use axum::extract::Extension;
use axum::http::{HeaderMap, StatusCode};
use chrono::Timelike as _;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::adapters::inbound::graphql::server::GatewayServices;
use crate::application::ports::extension::{
    ExtensionService, ExtensionServices, ServiceBinding,
};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::identity::IdentityService;
use crate::application::usecases::pipelines::PipelineService;
use crate::application::usecases::uploads::{
    Origin, StageScope, UploadDestination, UploadService,
};
use crate::domain::capabilities::CapabilityExecution;
use crate::domain::validate_tenant_id;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CallbackActor {
    tenant: String,
    user: String,
    #[serde(default)]
    pipeline_id: Option<String>,
    #[serde(default)]
    revision_id: Option<String>,
    #[serde(default)]
    resource_id: Option<String>,
}

fn supplied_bridge_key(headers: &HeaderMap) -> Option<&str> {
    let mut values = headers.get_all("x-extension-key").iter();
    let value = values.next()?;
    if values.next().is_some() {
        return None;
    }
    value.to_str().ok()
}

/// Tenant and user borrowed from a callback after live bridge authorization.
struct AuthorizedPrincipal<'a> {
    tenant: &'a str,
    user: &'a str,
}

struct CallbackAuthority<'a> {
    bridges: &'a ExtensionServices,
    identity: &'a IdentityService,
    authorization: &'a dyn Authorization,
}

#[derive(Serialize)]
struct Publication {
    pipeline_id: String,
    revision_id: String,
}

impl<'a> From<&'a GatewayServices> for CallbackAuthority<'a> {
    fn from(services: &'a GatewayServices) -> Self {
        Self {
            bridges: &services.extension,
            identity: &services.identity,
            authorization: services.authorization.as_ref(),
        }
    }
}

/// Rechecks the private bridge credential and the actor's current tenant
/// access.
async fn authorize_actor<'a>(
    bridge: Option<&dyn ExtensionService>,
    identity: &IdentityService,
    authorization: &dyn Authorization,
    headers: &HeaderMap,
    tenant: &'a str,
    user: &'a str,
) -> Result<AuthorizedPrincipal<'a>, (StatusCode, &'static str)> {
    const DENIED: (StatusCode, &str) =
        (StatusCode::FORBIDDEN, "Extension identity unavailable");

    let valid = bridge.zip(supplied_bridge_key(headers)).is_some_and(
        |(client, key)| {
            client.authenticates(key) &&
                client.binding().represents(tenant, user)
        },
    );
    if !valid {
        return Err(DENIED);
    }

    let canonical = validate_tenant_id(tenant).map_err(|_| DENIED)?;
    // Keep the exact identifier accepted by the extension principal wire
    // contract.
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
    Ok(AuthorizedPrincipal {
        tenant: canonical,
        user,
    })
}

/// Resolve the exact, currently active tenant release on every request.
pub(crate) async fn active_schema(
    pipelines: &PipelineService,
    binding: &ServiceBinding,
    tenant: &str,
    user: &str,
) -> Result<Value, (StatusCode, &'static str)> {
    if !binding.serves(tenant) {
        return Err((StatusCode::FORBIDDEN, "Extension identity unavailable"));
    }
    pipelines
        .require_active_callback_source(
            tenant,
            &binding.capability,
            &binding.version,
        )
        .await
        .map_err(|_| (StatusCode::FORBIDDEN, "Extension not active"))?;
    let catalog =
        pipelines.capabilities(tenant, user).await.map_err(|_| {
            (
                StatusCode::SERVICE_UNAVAILABLE,
                "Pipeline capability inventory unavailable",
            )
        })?;
    catalog
        .capabilities
        .into_iter()
        .find(|item| {
            item.id == binding.capability &&
                item.plugin_version.as_deref() ==
                    Some(binding.version.as_str()) &&
                item.execution == CapabilityExecution::Registered &&
                item.parameters_schema
                    .pointer("/x-galadril-resource-binding/version")
                    .and_then(Value::as_u64) ==
                    Some(1) &&
                item.parameters_schema
                    .pointer("/x-galadril-resource-binding/resource")
                    .and_then(Value::as_str) ==
                    Some(binding.resource.as_str())
        })
        .map(|item| item.parameters_schema)
        .ok_or((StatusCode::FORBIDDEN, "Extension not active"))
}

fn callback_query_context() -> QueryContext {
    QueryContext {
        hour_utc: i64::from(chrono::Utc::now().hour()),
        request_id: uuid::Uuid::new_v4().to_string(),
        ..Default::default()
    }
}

/// Returns resource policies or verifies a pinned, published pipeline
/// revision.
///
/// Resource discovery rechecks the current publication after matching the
/// immutable definition. A replaced or retired revision is omitted.
///
/// # Errors
///
/// Denies requests without a canonical, active tenant principal or current
/// pipeline authority. Rejects malformed resource IDs and reports unavailable
/// policy dependencies.
pub async fn authorize(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(actor): Json<CallbackActor>,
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
    authority: CallbackAuthority<'_>,
    pipelines: &PipelineService,
    headers: &HeaderMap,
    actor: &CallbackActor,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    let bridge = supplied_bridge_key(headers)
        .and_then(|key| authority.bridges.by_credential(key));
    let principal = authorize_actor(
        bridge,
        authority.identity,
        authority.authorization,
        headers,
        &actor.tenant,
        &actor.user,
    )
    .await?;

    let binding = bridge
        .ok_or((StatusCode::FORBIDDEN, "Extension unavailable"))?
        .binding();
    let schema =
        active_schema(pipelines, binding, principal.tenant, principal.user)
            .await?;
    if let Some(account) = &actor.resource_id {
        if !(1..=128).contains(&account.len()) ||
            !account.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
            })
        {
            return Err((StatusCode::BAD_REQUEST, "Invalid resource"));
        }
        let context = callback_query_context();
        let candidates = pipelines
            .list(principal.tenant, principal.user, &context, 100)
            .await
            .map_err(|_| {
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Extension pipelines unavailable",
                )
            })?;
        let resolve = |id: &str, version: Option<&str>| {
            (id == binding.capability &&
                version == Some(binding.version.as_str()))
            .then_some(&schema)
        };
        let mut publications = Vec::new();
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
                        "Extension authorization unavailable",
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
                        "Extension pipeline unavailable",
                    )
                })?;
            if pinned.is_some_and(|pinned| {
                super::resource_policy::selects(
                    &pinned.definition,
                    &binding.resource,
                    account,
                    resolve,
                )
            }) {
                publications.push(Publication {
                    pipeline_id: candidate.pipeline_id,
                    revision_id: revision,
                });
            }
        }
        if actor.pipeline_id.is_some() && publications.len() > 1 {
            return Err((
                StatusCode::FORBIDDEN,
                "Deployed resource configuration unavailable",
            ));
        }
        if !publications.is_empty() {
            // Pinned reads give historical definitions. Check all selected
            // revisions against one fresh, tenant-scoped publication snapshot.
            let current = pipelines
                .list(principal.tenant, principal.user, &context, 100)
                .await
                .map_err(|_| {
                    (
                        StatusCode::SERVICE_UNAVAILABLE,
                        "Extension pipelines unavailable",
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
            publications.retain(|publication| {
                published.get(&publication.pipeline_id) ==
                    Some(&publication.revision_id)
            });
        }
        return Ok(Json(json!({"active":true,"pipelines":publications})));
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
                    (StatusCode::FORBIDDEN, "Extension pipeline unavailable")
                })?;
            let published_revision =
                definition.as_ref().and_then(|definition| {
                    definition.published_revision_id.as_deref()
                });
            if published_revision != Some(revision.as_str()) {
                return Err((
                    StatusCode::FORBIDDEN,
                    "Extension pipeline unavailable",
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
                    (StatusCode::FORBIDDEN, "Extension pipeline unavailable")
                })?;
            if !permitted {
                return Err((
                    StatusCode::FORBIDDEN,
                    "Extension pipeline unavailable",
                ));
            }
        },
        (None, None) => {},
        _ => {
            return Err((
                StatusCode::FORBIDDEN,
                "Extension pipeline unavailable",
            ));
        },
    }
    Ok(Json(json!({"active": true})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IngestionRequest {
    declaration: Option<crate::domain::upload::Declaration>,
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

enum Ingestion<'a> {
    Stage(&'a crate::domain::upload::Declaration),
    Complete(UploadDestination<'a>),
}

impl IngestionRequest {
    // Validate after bridge authorization to keep input failures private.
    fn command(&self) -> Result<Ingestion<'_>, (StatusCode, &'static str)> {
        match (
            &self.operation,
            self.staging.as_deref(),
            self.name.as_deref(),
            self.declaration.as_ref(),
        ) {
            (IngestionOperation::Stage, None, None, Some(declaration)) => {
                Ok(Ingestion::Stage(declaration))
            },
            (
                IngestionOperation::Complete,
                Some(staging_key),
                Some(target_name),
                None,
            ) if staging_key.len() <= 2048 && target_name.len() <= 255 => {
                Ok(Ingestion::Complete(UploadDestination {
                    staging_key,
                    target_name,
                    group_id: Some(&self.group),
                }))
            },
            _ => Err((
                StatusCode::BAD_REQUEST,
                "Invalid extension ingestion request",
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
        &services.pipelines,
        &services.uploads,
        &headers,
        &input,
    )
    .await
}

async fn ingest_request(
    authority: CallbackAuthority<'_>,
    pipelines: &PipelineService,
    uploads: &UploadService,
    headers: &HeaderMap,
    input: &IngestionRequest,
) -> Result<Json<Value>, (StatusCode, &'static str)> {
    let bridge = supplied_bridge_key(headers)
        .and_then(|key| authority.bridges.by_credential(key));
    let principal = authorize_actor(
        bridge,
        authority.identity,
        authority.authorization,
        headers,
        &input.tenant,
        &input.user,
    )
    .await?;

    let binding = bridge
        .ok_or((StatusCode::FORBIDDEN, "Extension unavailable"))?
        .binding();
    active_schema(pipelines, binding, principal.tenant, principal.user)
        .await?;
    if input.group != binding.group {
        return Err((
            StatusCode::FORBIDDEN,
            "Extension ingestion unavailable",
        ));
    }

    let command = input.command()?;
    let context = callback_query_context();
    let origin = Origin {
        issuer: &binding.issuer,
        capability: Some((&binding.capability, &binding.version)),
    };
    let result = match command {
        Ingestion::Stage(declaration) => uploads
            .request_staging_upload(principal.tenant, principal.user, &context, StageScope{group:Some(&binding.group),origin},declaration.clone())
            .await
            .map(|staging| json!({"data":{"requestStagingUpload":{"stageStatus":staging.stage_status,"uploadUrl":staging.upload_url,"stagingKey":staging.staging_key,"headers":staging.headers.into_iter().map(|(name,value)|json!({"name":name,"value":value})).collect::<Vec<_>>()}}})),
        Ingestion::Complete(destination) => uploads
            .complete_upload(principal.tenant, principal.user, origin, &context, destination)
            .await
            .map(|key| json!({"data":{"completeUpload":key}})),
    };
    result.map(Json).map_err(|_| {
        tracing::warn!(event.name = "extension.ingestion.refused");
        (StatusCode::FORBIDDEN, "Extension ingestion unavailable")
    })
}

#[cfg(test)]
#[path = "extension_http_tests.rs"]
mod http_tests;

#[cfg(test)]
mod tests {
    use axum::http::HeaderValue;

    use super::{HeaderMap, StatusCode, authorize_actor, supplied_bridge_key};

    #[test]
    fn only_a_single_text_bridge_key_is_accepted() -> anyhow::Result<()> {
        let mut headers = HeaderMap::new();
        assert_eq!(supplied_bridge_key(&headers), None);

        headers.insert("x-extension-key", HeaderValue::from_static("fixture"));
        assert_eq!(supplied_bridge_key(&headers), Some("fixture"));

        headers.append("x-extension-key", HeaderValue::from_static("fixture"));
        assert_eq!(supplied_bridge_key(&headers), None);

        headers.remove("x-extension-key");
        headers.insert("x-extension-key", HeaderValue::from_bytes(&[0x80])?);
        assert_eq!(supplied_bridge_key(&headers), None);
        Ok(())
    }

    #[test]
    fn ingestion_commands_require_the_fields_for_the_requested_operation()
    -> anyhow::Result<()> {
        use super::{Ingestion, IngestionRequest, json};

        for (fields, valid) in [
            (json!({"operation":"stage"}), false),
            (
                json!({"operation":"stage","declaration":crate::domain::upload::Declaration::fixture("record.dat")}),
                true,
            ),
            (json!({"operation":"stage","name":"record.dat"}), false),
            (json!({"operation":"complete","staging":"staged"}), false),
            (
                json!({"operation":"complete","staging":"staged","name":"record.dat"}),
                true,
            ),
            (
                json!({"operation":"complete","staging":"x".repeat(2049),"name":"record.dat"}),
                false,
            ),
            (
                json!({"operation":"complete","staging":"staged","name":"x".repeat(256)}),
                false,
            ),
        ] {
            let mut input =
                json!({"tenant":"tenant","user":"user","group":"samples"});
            let (Some(input_fields), Some(command_fields)) =
                (input.as_object_mut(), fields.as_object())
            else {
                anyhow::bail!("Expected object fixtures");
            };
            input_fields.extend(command_fields.clone());

            let request: IngestionRequest = serde_json::from_value(input)?;
            let command = request.command();
            assert_eq!(command.is_ok(), valid);
            if let Ok(Ingestion::Complete(destination)) = command {
                assert_eq!(destination.staging_key, "staged");
                assert_eq!(destination.target_name, "record.dat");
                assert_eq!(destination.group_id, Some("samples"));
            }
        }
        Ok(())
    }

    #[tokio::test]
    async fn extension_callback_requires_the_bridge_key_and_live_tenant_access()
    -> anyhow::Result<()> {
        use crate::adapters::outbound::extension::ExtensionClient;
        use crate::application::test_support::{
            AuthorizationDecision, TestAuthorization, identity,
        };

        let key = "a".repeat(32);
        let bridge = ExtensionClient::fixture_for(
            "http://127.0.0.1",
            secrecy::SecretString::from(key.clone()),
            r#"{"tenant":"tenant","user":"user"}"#,
        )?;
        let mut headers = HeaderMap::new();
        let long_tenant = "t".repeat(65);
        let long_user = "u".repeat(257);
        let valid_key = key.as_str();
        let allowed_decision = AuthorizationDecision::Allow;
        for (credential, tenant, user, active, decision, allowed) in [
            ("bad", "tenant", "user", true, allowed_decision, false),
            (valid_key, "other", "user", true, allowed_decision, false),
            (valid_key, "tenant", "other", true, allowed_decision, false),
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
            headers
                .insert("x-extension-key", HeaderValue::from_str(credential)?);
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
                    Err((
                        StatusCode::FORBIDDEN,
                        "Extension identity unavailable",
                    ))
                }
            );
        }
        Ok(())
    }

    #[tokio::test]
    async fn extension_callback_rejects_noncanonical_principals()
    -> anyhow::Result<()> {
        use crate::adapters::outbound::extension::ExtensionClient;
        use crate::application::test_support::{
            AuthorizationDecision, TestAuthorization, identity,
        };

        let key = "a".repeat(32);
        let bridge = ExtensionClient::fixture_for(
            "http://127.0.0.1",
            secrecy::SecretString::from(key.clone()),
            r#"{"tenant":"tenant","user":"service:user_name@fixture.example"}"#,
        )?;
        let mut headers = HeaderMap::new();
        headers.insert("x-extension-key", HeaderValue::from_str(&key)?);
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
