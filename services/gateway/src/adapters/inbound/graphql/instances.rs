//! Only a release selector and replacement data cross the API boundary.
//! Domain diagnostics, predicates and rejected values stay out of responses.

use juniper::{FieldError, FieldResult};
use serde::de::DeserializeOwned;
use serde_json::Value;

use super::context::AppContext;
use super::schema::DynamicJson;
use crate::application::usecases::instances::{Conflict, Installation};
use crate::application::usecases::pengolo::Principal;

fn unavailable(code: &'static str) -> FieldError {
    tracing::info!(event.name = "plugin.instance.rejected", code);
    FieldError::new(
        "Plugin instance unavailable",
        juniper::graphql_value!({"code":code}),
    )
}

#[expect(
    clippy::needless_pass_by_value,
    reason = "Result::map_err consumes the source error at this transport boundary"
)]
fn failure(error: anyhow::Error) -> FieldError {
    if error.is::<Conflict>() {
        unavailable("INSTANCE_CONFLICT")
    } else {
        unavailable("FORBIDDEN")
    }
}

fn principal(ctx: &AppContext) -> FieldResult<Principal<'_>> {
    ctx.verify_authentication().map_err(failure)?;
    Ok(Principal {
        tenant: &ctx.tenant_id,
        user: &ctx.user_id,
        context: &ctx.authz_context,
    })
}

fn parse<T: DeserializeOwned>(value: Value) -> FieldResult<T> {
    let invalid = || unavailable("INSTANCE_INVALID");
    if serde_json::to_vec(&value).map_err(|_| invalid())?.len() > 256 * 1024 {
        return Err(invalid());
    }
    serde_json::from_value(value).map_err(|_| invalid())
}

#[tracing::instrument(skip_all, name = "plugin.instance.query")]
pub(super) async fn query(
    ctx: &AppContext,
    installation: &Installation,
    request: Value,
) -> FieldResult<DynamicJson> {
    let actor = principal(ctx)?;
    let result = ctx
        .instances
        .query(&actor, installation, parse(request)?)
        .await
        .map_err(failure)?;
    ctx.verify_authentication().map_err(failure)?;
    Ok(DynamicJson(result))
}

#[tracing::instrument(skip_all, name = "plugin.instance.migrate")]
pub(super) async fn migrate(
    ctx: &AppContext,
    installation: &Installation,
    request: Value,
) -> FieldResult<DynamicJson> {
    let actor = principal(ctx)?;
    let saved = ctx
        .instances
        .migrate(&actor, installation, parse(request)?)
        .await
        .map_err(failure)?;
    ctx.verify_authentication().map_err(failure)?;
    tracing::info!(
        event.name = "plugin.instance.migrated",
        count = saved.len()
    );
    serde_json::to_value(saved)
        .map(DynamicJson)
        .map_err(|_| unavailable("FORBIDDEN"))
}

#[tracing::instrument(skip_all, name = "plugin.instance.reserve")]
pub(super) async fn reserve(
    ctx: &AppContext,
    installation: &Installation,
    symbol: &str,
) -> FieldResult<String> {
    let actor = principal(ctx)?;
    let id = ctx
        .instances
        .reserve(&actor, installation, symbol)
        .await
        .map_err(failure)?;
    ctx.verify_authentication().map_err(failure)?;
    Ok(id)
}

#[tracing::instrument(skip_all, name = "plugin.instance.commit")]
pub(super) async fn commit(
    ctx: &AppContext,
    installation: &Installation,
    request: Value,
) -> FieldResult<DynamicJson> {
    let actor = principal(ctx)?;
    let saved = ctx
        .instances
        .commit(&actor, installation, parse(request)?)
        .await
        .map_err(failure)?;
    ctx.verify_authentication().map_err(failure)?;
    tracing::info!(
        event.name = "plugin.instance.committed",
        revision = saved.revision
    );
    serde_json::to_value(saved)
        .map(DynamicJson)
        .map_err(|_| unavailable("FORBIDDEN"))
}
