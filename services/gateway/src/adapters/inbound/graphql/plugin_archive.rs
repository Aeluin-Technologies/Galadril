//! GraphQL boundary for data-only plugin package quarantine.

use juniper::{FieldError, FieldResult};

use super::context::AppContext;
use super::schema::DynamicJson;
use crate::application::ports::plugin_archive::PluginArchiveError;

pub(super) async fn can_import(ctx: &AppContext) -> FieldResult<bool> {
    ctx.verify_authentication()
        .map_err(|_| public_error(PluginArchiveError::Denied))?;
    ctx.iam_admin
        .can_import_plugin(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context)
        .await
        .map_err(public_error)
}

pub(super) async fn pending(
    ctx: &AppContext,
    limit: usize,
) -> FieldResult<DynamicJson> {
    if ctx.verify_authentication().is_err() {
        return Ok(DynamicJson(serde_json::Value::Array(Vec::new())));
    }
    let mut receipts = ctx
        .iam_admin
        .pending_plugin_archives(
            &ctx.tenant_id,
            &ctx.user_id,
            &ctx.authz_context,
        )
        .await
        .map_err(public_error)?;
    receipts.truncate(limit);
    serde_json::to_value(receipts)
        .map(DynamicJson)
        .map_err(|_| public_error(PluginArchiveError::Unavailable))
}

pub(super) async fn import(
    ctx: &AppContext,
    archive: &str,
) -> FieldResult<DynamicJson> {
    ctx.verify_authentication()
        .map_err(|_| public_error(PluginArchiveError::Denied))?;
    let receipt = ctx
        .iam_admin
        .import_plugin_archive(
            &ctx.tenant_id,
            &ctx.user_id,
            &ctx.authz_context,
            archive,
        )
        .await
        .map_err(public_error)?;
    serde_json::to_value(receipt)
        .map(DynamicJson)
        .map_err(|_| public_error(PluginArchiveError::Unavailable))
}

fn public_error(error: PluginArchiveError) -> FieldError {
    let (code, message) = match error {
        PluginArchiveError::Denied => {
            ("FORBIDDEN", "Plugin archive submission is not authorized")
        },
        PluginArchiveError::Invalid => (
            "BAD_USER_INPUT",
            "The plugin ZIP does not meet the archive requirements",
        ),
        PluginArchiveError::Quota => (
            "PLUGIN_ARCHIVE_QUOTA",
            "The tenant's plugin archive quarantine is full",
        ),
        PluginArchiveError::Unavailable => (
            "PLUGIN_ARCHIVE_UNAVAILABLE",
            "Plugin archive quarantine is unavailable",
        ),
    };
    FieldError::new(message, juniper::graphql_value!({"code": code}))
}
