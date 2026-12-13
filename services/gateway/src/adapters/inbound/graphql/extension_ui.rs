//! Projects declared UI and Marketplace entries under live tenant authority.

use galadril_registry::domain::frontend::FrontendDescriptor;
use juniper::{FieldError, FieldResult};
use serde_json::Value;

use super::capabilities::discovery_error;
use super::context::AppContext;
use super::schema::DynamicJson;
use crate::application::ports::capability_activation::{
    CapabilityActivationRequest, CapabilityActivationState,
};
use crate::application::ports::extension::{
    ExtensionRejection, ExtensionService, ServiceBinding,
};
use crate::application::usecases::capabilities::DiscoveryError;
use crate::application::usecases::executable_capabilities::ExecutableCapability;
use crate::application::usecases::extension_frontend::FrontendRelease;

fn forbidden() -> FieldError {
    tracing::info!(
        event.name = "extension.operation.denied",
        "Extension authorization denied"
    );
    FieldError::new(
        "Extension unavailable or denied",
        juniper::graphql_value!({"code": "FORBIDDEN"}),
    )
}

fn service_for<'a>(
    ctx: &'a AppContext,
    release: &FrontendRelease,
) -> Option<&'a dyn ExtensionService> {
    let service = ctx.extension.for_release(
        &ctx.tenant_id,
        &release.capability_id,
        &release.version,
    )?;
    let binding = service.binding();
    (binding.permits_installation(release.installation.as_ref()) &&
        supports_frontend(binding, &release.frontend))
    .then_some(service)
}

fn supports_frontend(
    binding: &ServiceBinding,
    frontend: &FrontendDescriptor,
) -> bool {
    frontend.actions().all(|action| {
        binding.permits_action(action) &&
            (!matches!(action, "resource_options" | "consent_providers") ||
                binding.permits_read(action))
    }) && frontend
        .read_actions()
        .all(|action| binding.permits_read(action))
}

pub(super) async fn inventory(ctx: &AppContext) -> FieldResult<DynamicJson> {
    ctx.verify_authentication()
        .map_err(|_| discovery_error(DiscoveryError::Forbidden))?;
    let releases = ctx
        .pipelines
        .frontend_releases(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context)
        .await
        .map_err(discovery_error)?;
    let available: Vec<_> = releases
        .into_iter()
        .filter(|release| {
            !release.frontend.has_actions() ||
                service_for(ctx, release).is_some()
        })
        .collect();
    serde_json::to_value(available)
        .map(DynamicJson)
        .map_err(|_| discovery_error(DiscoveryError::Unavailable))
}

pub(super) async fn marketplace(ctx: &AppContext) -> FieldResult<DynamicJson> {
    ctx.verify_authentication()
        .map_err(|_| discovery_error(DiscoveryError::Forbidden))?;
    let releases = ctx
        .pipelines
        .marketplace(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context)
        .await
        .map_err(discovery_error)?;
    serde_json::to_value(releases)
        .map(DynamicJson)
        .map_err(|_| discovery_error(DiscoveryError::Unavailable))
}

pub(super) async fn exact_release(
    ctx: &AppContext,
    capability_id: &str,
    version: &str,
    revision: &str,
) -> FieldResult<FrontendRelease> {
    ctx.verify_authentication().map_err(|_| forbidden())?;
    let selection = CapabilityActivationRequest::new(
        capability_id,
        version,
        CapabilityActivationState::Active,
        Some(revision),
    )
    .map_err(|_| forbidden())?;
    let activation = selection
        .expected_activation_revision()
        .ok_or_else(forbidden)?;
    ctx.pipelines
        .require_frontend_release(
            &ctx.tenant_id,
            &ctx.user_id,
            &ctx.authz_context,
            ExecutableCapability {
                id: capability_id,
                version: Some(version),
            },
            activation,
        )
        .await
        .map_err(|_| forbidden())
}

/// Resolves authorization before forwarding the registered operation as the
/// authenticated actor. The bridge applies its own resource-specific checks.
#[tracing::instrument(skip_all, name = "extension.operation")]
pub(super) async fn operation(
    ctx: &AppContext,
    capability_id: &str,
    version: &str,
    revision: &str,
    request: &Value,
) -> FieldResult<DynamicJson> {
    let release = exact_release(ctx, capability_id, version, revision).await?;
    let action = request
        .get("operation")
        .and_then(Value::as_str)
        .filter(|action| release.frontend.permits_action(action))
        .ok_or_else(forbidden)?;
    let service = service_for(ctx, &release).ok_or_else(forbidden)?;
    if let Some(target) = request.get("target_user") {
        require_member(ctx, target).await?;
    }
    if action == "grant" {
        let target = request.get("user").ok_or_else(forbidden)?;
        require_member(ctx, target).await?;
    }
    let result = service
        .operation(
            &ctx.tenant_id,
            &ctx.user_id,
            request,
            release.installation.as_ref(),
        )
        .await;
    let outcome = match &result {
        Ok(_) => "ACCEPTED",
        Err(error) => error
            .downcast_ref::<ExtensionRejection>()
            .map_or("EXTENSION_FAILED", |rejection| rejection.code()),
    };
    tracing::info!(
        event.name = "extension.operation.completed",
        capability = %release.capability_id,
        version = %release.version,
        %revision,
        action,
        outcome,
        "Extension operation completed"
    );
    result.map(DynamicJson).map_err(|_| {
        FieldError::new(
            "Extension operation unavailable or denied",
            juniper::graphql_value!({"code": outcome}),
        )
    })
}

async fn require_member(ctx: &AppContext, target: &Value) -> FieldResult<()> {
    let member = target
        .as_str()
        .filter(|value| {
            (1..=256).contains(&value.len()) &&
                !value.chars().any(char::is_control)
        })
        .ok_or_else(forbidden)?;
    ctx.identity
        .verify_user(&ctx.tenant_id, member)
        .await
        .map_err(|_| forbidden())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn operator_read_permission_is_required_for_automatic_panel_actions()
    -> anyhow::Result<()> {
        let binding = ServiceBinding::parse(
            r#"{"protocol":1,"capability":"fixture.observe","version":"1","resource":"resource","group":"samples","issuer":"service:fixture","allowed_actions":["accounts","rotate"],"read_actions":["accounts"]}"#,
            r#"{"tenant":"tenant","user":"owner"}"#,
        )?.validate()?;
        let descriptor = |implicit: &str| {
            FrontendDescriptor::parse(
                &serde_json::json!({
                    "version": 1,
                    "permission": "view",
                    "entries": [{
                        "id": "edit", "kind": "form", "title": "Edit",
                        "action": "rotate",
                        "fields": [{
                            "id": "account", "label": "Account",
                            "type": "resource", "optionsAction": implicit,
                        }],
                    }],
                    "actions": ["rotate", "accounts"],
                })
                .to_string(),
            )
        };
        assert!(supports_frontend(&binding, &descriptor("accounts")?));
        assert!(!supports_frontend(&binding, &descriptor("rotate")?));
        Ok(())
    }
}
