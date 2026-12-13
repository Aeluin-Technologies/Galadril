//! Confidential document requests and ordinary vault commands are disjoint.

use std::time::{Duration, SystemTime, UNIX_EPOCH};

use super::*;
use crate::adapters::inbound::graphql::context::remaining_authentication;
use crate::application::usecases::chat_tools::plugin_documents::DocumentRequest;
use crate::application::usecases::pengolo::Principal;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Envelope {
    document: DocumentRequest,
}

async fn compile(
    services: &GatewayServices,
    claims: &Claims,
    document: DocumentRequest,
) -> Result<Zeroizing<Vec<u8>>> {
    let context = request_context(services, claims.clone());
    let selection = &document.installation;
    let release = exact_release(
        &context,
        &selection.capability_id,
        &selection.version,
        &selection.revision,
    )
    .await
    .map_err(|_| anyhow::anyhow!("Unavailable release"))?;
    let lifetime = remaining_authentication(
        claims.exp,
        SystemTime::now().duration_since(UNIX_EPOCH)?,
    )?
    .min(Duration::from_secs(50));
    let actor = Principal {
        user: &context.user_id,
        tenant: &context.tenant_id,
        context: &context.authz_context,
    };
    let pdf = tokio::time::timeout(
        lifetime,
        services.chat_tools.private_document(
            &actor,
            document,
            &release,
            &services.instances,
            &services.vault,
            lifetime,
        ),
    )
    .await??;
    validate_session(services, claims)
        .await
        .map_err(|_| anyhow::anyhow!("Session revoked"))?;
    context.verify_authentication()?;
    Ok(pdf)
}

#[tracing::instrument(skip_all)]
pub(super) async fn download(
    services: &GatewayServices,
    claims: &Claims,
    request: Envelope,
) -> Response {
    let Ok(pdf) = compile(services, claims, request.document).await else {
        tracing::warn!(event.name = "plugin_document.denied");
        return StatusCode::FORBIDDEN.into_response();
    };
    tracing::info!(event.name = "plugin_document.delivered");
    (
        [
            (header::CACHE_CONTROL, "private, no-store"),
            (header::CONTENT_TYPE, "application/pdf"),
            (
                header::CONTENT_DISPOSITION,
                "attachment; filename=document.pdf",
            ),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        ],
        Bytes::from_owner(pdf),
    )
        .into_response()
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn only_a_handle_can_select_a_private_template_field() -> Result<()> {
        let id = Uuid::new_v4().to_string();
        let request = json!({"document": {
            "installation": {
                "capability_id": "prism.algorithm.sample", "version": "1.0.0",
                "revision": id, "workspace_id": id
            },
            "instance_id": id, "instance_revision": 1,
            "sources":[{"instance_id":id, "instance_revision":1}],
            "template_id": "f".repeat(32), "template_version": "a".repeat(64),
            "bindings": [{"slot": "annotation", "reference": id, "revision": 1}],
            "variables": {}
        }});
        let wire = serde_json::to_vec(&request)?;
        assert!(serde_json::from_slice::<Envelope>(&wire).is_ok());
        assert!(decode_request(&wire).is_none());
        let mut missing = request.clone();
        missing
            .pointer_mut("/document")
            .and_then(serde_json::Value::as_object_mut)
            .context("Missing document")?
            .remove("sources");
        assert!(serde_json::from_value::<Envelope>(missing).is_err());
        for (path, field) in [
            ("", "command"),
            ("/document", "source"),
            ("/document", "owner"),
            ("/document/sources/0", "workspace_id"),
            ("/document/sources/0", "value"),
            ("/document/bindings/0", "value"),
        ] {
            let mut other = request.clone();
            other
                .pointer_mut(path)
                .and_then(serde_json::Value::as_object_mut)
                .context("Invalid test path")?
                .insert(field.into(), json!("disallowed"));
            assert!(serde_json::from_value::<Envelope>(other).is_err());
        }
        Ok(())
    }
}
