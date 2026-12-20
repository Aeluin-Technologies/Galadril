//! Dedicated authenticated HTTP boundary. GraphQL, MCP and plugin tool inputs
//! never receive the private value, even on deserialization failure.

mod document;

use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use axum::body::{Body, Bytes};
use axum::extract::Extension;
use axum::http::{StatusCode, header};
use axum::response::{IntoResponse, Response};
use futures::StreamExt as _;
use secrecy::zeroize::{Zeroize as _, Zeroizing};
use secrecy::{ExposeSecret as _, SecretString};
use serde::Deserialize;
use uuid::Uuid;

use super::auth::Claims;
use super::context::AppContext;
use super::extension_ui::exact_release;
use super::server::{GatewayServices, request_context, validate_session};
use crate::application::ports::capability_activation::{
    CapabilityActivationRequest, CapabilityActivationState,
};
use crate::application::usecases::authorization::Permission;
use crate::application::usecases::vault::{Output, Receipt};
use crate::domain::plugin_vault::{Handle, OwnerCommand, Scope};

pub(super) const PATH: &str = "/plugin-vault/v1";
pub(super) const MAX_BYTES: usize = 32 * 1024;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    capability_id: String,
    version: String,
    installation_id: String,
    workspace_id: String,
    resource_id: String,
    slot: String,
    command: Operation,
}

#[derive(Deserialize)]
#[serde(variant_identifier, rename_all = "snake_case")]
enum Action {
    Recover,
    Create,
    Update,
    Pseudonymize,
    HumanRead,
    Rotate,
    Revoke,
    Delete,
}

// Deserialize only named scalar fields. An explicitly supplied null is not
// equivalent to an absent field. Never buffer arbitrary tagged JSON content.
fn present<'de, D, T>(input: D) -> Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: Deserialize<'de>,
{
    T::deserialize(input).map(Some)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CommandFields {
    operation: Action,
    #[serde(default, deserialize_with = "present")]
    reference: Option<String>,
    #[serde(default, deserialize_with = "present")]
    revision: Option<i64>,
    #[serde(default, deserialize_with = "present")]
    value: Option<SecretString>,
    #[serde(default, deserialize_with = "present")]
    identifier: Option<SecretString>,
}

struct Operation(OwnerCommand);

impl<'de> Deserialize<'de> for Operation {
    fn deserialize<D: serde::Deserializer<'de>>(
        input: D,
    ) -> Result<Self, D::Error> {
        struct CommandVisitor;
        impl<'de> serde::de::Visitor<'de> for CommandVisitor {
            type Value = Operation;

            fn expecting(
                &self,
                out: &mut std::fmt::Formatter<'_>,
            ) -> std::fmt::Result {
                out.write_str("a vault command object")
            }

            fn visit_map<M: serde::de::MapAccess<'de>>(
                self,
                map: M,
            ) -> Result<Operation, M::Error> {
                let fields = CommandFields::deserialize(
                    serde::de::value::MapAccessDeserializer::new(map),
                )?;
                fields.parse().map(Operation).map_err(|_| {
                    serde::de::Error::custom("Invalid vault command")
                })
            }
        }
        input.deserialize_map(CommandVisitor)
    }
}

impl CommandFields {
    fn parse(self) -> Result<OwnerCommand> {
        let handle = match (self.reference, self.revision) {
            (None, None) => None,
            (Some(reference), Some(revision)) => {
                Some(Handle::parse(&reference, revision)?)
            },
            _ => anyhow::bail!("Incomplete vault handle"),
        };
        let command =
            match (self.operation, handle, self.value, self.identifier) {
                (Action::Recover, None, None, None) => OwnerCommand::Recover,
                (Action::Create, None, Some(value), None) => {
                    OwnerCommand::Create(value)
                },
                (Action::Update, Some(h), Some(value), None) => {
                    OwnerCommand::Update(h, value)
                },
                (Action::Pseudonymize, Some(h), None, Some(id)) => {
                    OwnerCommand::Pseudonymize(h, id)
                },
                (Action::HumanRead, Some(h), None, None) => {
                    OwnerCommand::HumanRead(h)
                },
                (Action::Rotate, Some(h), None, None) => {
                    OwnerCommand::Rotate(h)
                },
                (Action::Revoke, Some(h), None, None) => {
                    OwnerCommand::Revoke(h)
                },
                (Action::Delete, Some(h), None, None) => {
                    OwnerCommand::Delete(h)
                },
                _ => anyhow::bail!("Invalid vault command fields"),
            };
        command.validate_payload()?;
        Ok(command)
    }
}

fn coordinate(value: &str) -> Result<Uuid> {
    let id = Uuid::parse_str(value)?;
    ensure!(
        !id.is_nil() && id.to_string() == value,
        "Invalid coordinate"
    );
    Ok(id)
}

async fn execute(
    services: &GatewayServices,
    context: &AppContext,
    request: Request,
) -> Result<Receipt> {
    context.verify_authentication()?;
    let selection = CapabilityActivationRequest::new(
        &request.capability_id,
        &request.version,
        CapabilityActivationState::Active,
        Some(&request.installation_id),
    )?;
    let scope = Scope {
        tenant: &context.tenant_id,
        owner: &context.user_id,
        capability: &request.capability_id,
        version: &request.version,
        installation: selection
            .expected_activation_revision()
            .context("Missing installation")?,
        workspace: coordinate(&request.workspace_id)?,
        resource: coordinate(&request.resource_id)?,
        slot: &request.slot,
    };
    let command = request.command.0;
    let resolve = || {
        exact_release(
            context,
            scope.capability,
            scope.version,
            &request.installation_id,
        )
    };
    let authorized = resolve().await.ok().filter(|release| {
        release.capability_id == scope.capability &&
            release.version == scope.version &&
            release.revision == scope.installation
    });
    if command.erases() {
        // An owner after deactivation can still erase using the original
        // namespace.
        let scope = match &authorized {
            Some(release) => Scope {
                version: &release.installation_version,
                installation: release.installation_id,
                ..scope
            },
            None => scope,
        };
        context
            .identity
            .verify_user(scope.tenant, scope.owner)
            .await?;
        ensure!(
            services
                .authorization
                .is_authorized(
                    scope.owner,
                    scope.tenant,
                    Permission::View,
                    "tenant",
                    scope.tenant,
                    Some(&context.authz_context)
                )
                .await?,
            "Inactive owner"
        );
        return services.vault.execute(&scope, None, command).await;
    }
    let release = authorized.context("Inactive release")?;
    let scope = Scope {
        version: &release.installation_version,
        installation: release.installation_id,
        ..scope
    };
    let requirement =
        release.frontend.business_context().and_then(|business| {
            business.vault.iter().find(|r| r.slot == scope.slot)
        });
    context.verify_authentication()?;
    let receipt = services.vault.execute(&scope, requirement, command).await?;
    if !matches!(receipt.output, Output::Opaque) {
        // A release can be deactivated during decryption or audit commit.
        resolve()
            .await
            .map_err(|_| anyhow::anyhow!("Inactive release"))?;
        context.verify_authentication()?;
    }
    Ok(receipt)
}

#[derive(serde::Serialize)]
struct WireReceipt<'a> {
    reference: String,
    revision: i64,
    #[serde(skip_serializing_if = "Option::is_none")]
    value: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pseudonym: Option<&'a str>,
}

/// Count bytes across frames, independently of the declared length. Replace
/// each full allocation under a wiping guard, since Vec growth can release
/// plaintext without clearing it. Shared frames remain transport-owned.
pub(super) async fn protected_body(
    body: Body,
) -> Result<Zeroizing<Vec<u8>>, StatusCode> {
    let mut buffer = Zeroizing::new(Vec::new());
    let mut stream = body.into_data_stream();
    while let Some(frame) = stream.next().await {
        let bytes = frame.map_err(|_| StatusCode::BAD_REQUEST)?;
        let fits = bytes.len() <= MAX_BYTES - buffer.len();
        if fits {
            let needed = buffer.len() + bytes.len();
            if needed > buffer.capacity() {
                let mut larger = Zeroizing::new(Vec::with_capacity(
                    needed.next_power_of_two(),
                ));
                larger.extend_from_slice(&buffer);
                buffer = larger;
            }
            buffer.extend_from_slice(&bytes);
        }
        if let Ok(mut owned) = bytes.try_into_mut() {
            owned.as_mut().zeroize();
        }
        if !fits {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
    }
    Ok(buffer)
}

/// Restrict decoder scratch storage to this synchronous scope. Never expose a
/// parser error, which may contain parts of the input, to tracing or callers.
fn decode_request(bytes: &[u8]) -> Option<Request> {
    let body = bytes.trim_ascii();
    if !body.starts_with(b"{") || !body.ends_with(b"}") {
        return None;
    }
    let mut decoder = serde_json::Deserializer::from_slice(body);
    let request = Request::deserialize(&mut decoder).ok()?;
    decoder.end().ok()?;
    (1..=128).contains(&request.slot.len()).then_some(request)
}

/// A JSON control byte can expand to six bytes. Reserve the complete bound
/// before writing so that growth cannot leave a discarded plaintext buffer.
/// Bytes retains the wiping owner until the last response frame is released.
fn private_response(wire: &WireReceipt<'_>) -> Response {
    let text_len = wire.value.map_or(0, str::len) +
        wire.pseudonym.map_or(0, str::len) +
        wire.reference.len();
    let mut buffer = Zeroizing::new(Vec::with_capacity(128 + 6 * text_len));
    if serde_json::to_writer(&mut *buffer, wire).is_err() {
        return StatusCode::INTERNAL_SERVER_ERROR.into_response();
    }
    (
        [
            (header::CACHE_CONTROL, "private, no-store"),
            (header::CONTENT_TYPE, "application/json"),
        ],
        Bytes::from_owner(buffer),
    )
        .into_response()
}

#[tracing::instrument(skip_all)]
pub(super) async fn owner(
    Extension(services): Extension<Arc<GatewayServices>>,
    claims: Claims,
    request: axum::extract::Request,
) -> Response {
    let is_json = request
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|h| h.to_str().ok())
        .and_then(|s| s.split(';').next())
        .map(str::trim) ==
        Some("application/json");
    let bytes = match protected_body(request.into_body()).await {
        Ok(bytes) => bytes,
        Err(status) => return status.into_response(),
    };
    if let Err(status) = validate_session(&services, &claims).await {
        return status.into_response();
    }
    if !is_json {
        return StatusCode::BAD_REQUEST.into_response();
    }
    if bytes.trim_ascii().starts_with(b"{") &&
        let Ok(request) =
            serde_json::from_slice::<document::Envelope>(&bytes)
    {
        drop(bytes);
        return document::download(&services, &claims, request).await;
    }
    let Some(request) = decode_request(&bytes) else {
        return StatusCode::BAD_REQUEST.into_response();
    };
    drop(bytes);
    let context = request_context(&services, claims.clone());
    let Ok(receipt) = execute(&services, &context, request).await else {
        tracing::warn!(event.name = "plugin_vault.operation.denied");
        return StatusCode::FORBIDDEN.into_response();
    };
    if !matches!(receipt.output, Output::Opaque) &&
        let Err(status) = validate_session(&services, &claims).await
    {
        return status.into_response();
    }
    let (value, pseudonym) = match &receipt.output {
        Output::Opaque => (None, None),
        Output::Human(value) => (Some(value.expose_secret()), None),
        Output::Pseudonym(alias) => (None, Some(alias.as_str())),
    };
    let wire = WireReceipt {
        reference: receipt.handle.reference.to_string(),
        revision: receipt.handle.revision,
        value,
        pseudonym,
    };
    private_response(&wire)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn streamed_body_is_bounded_even_without_content_length()
    -> Result<()> {
        let chunks = futures::stream::iter([
            Ok::<_, std::io::Error>(Bytes::from(vec![b'a'; MAX_BYTES - 1])),
            Ok(Bytes::from_static(b"b")),
        ]);
        assert!(matches!(
            protected_body(Body::from_stream(chunks)).await,
            Ok(body) if body.len() == MAX_BYTES && body.last() == Some(&b'b')
        ));
        let chunks = futures::stream::iter([
            Ok::<_, std::io::Error>(Bytes::from(vec![b'a'; MAX_BYTES])),
            Ok(Bytes::from_static(b"b")),
        ]);
        assert!(matches!(
            protected_body(Body::from_stream(chunks)).await,
            Err(StatusCode::PAYLOAD_TOO_LARGE)
        ));
        let chunks = futures::stream::iter([
            Ok(Bytes::from_static(b"{")),
            Err(std::io::Error::other("transport failed")),
        ]);
        assert!(matches!(
            protected_body(Body::from_stream(chunks)).await,
            Err(StatusCode::BAD_REQUEST)
        ));
        let chunks = futures::stream::iter([
            Ok::<_, std::io::Error>(Bytes::from_static(b"{")),
            Ok(Bytes::from_static(b"}")),
        ]);
        let protected: Zeroizing<Vec<u8>> =
            protected_body(Body::from_stream(chunks))
                .await
                .map_err(|_| anyhow::anyhow!("Body rejected"))?;
        assert!(protected.as_slice() == b"{}");
        assert!(protected.capacity() < MAX_BYTES);
        Ok(())
    }

    #[tokio::test]
    async fn private_response_preserves_json_escaping_and_cache_controls()
    -> Result<()> {
        let value = "\u{0001}".repeat(16_384);
        let wire = WireReceipt {
            reference: Uuid::new_v4().to_string(),
            revision: i64::MAX,
            value: Some(&value),
            pseudonym: None,
        };
        let response = private_response(&wire);
        assert_eq!(response.status(), StatusCode::OK);
        let headers = response.headers();
        assert_eq!(
            headers
                .get(header::CACHE_CONTROL)
                .and_then(|v| v.to_str().ok()),
            Some("private, no-store")
        );
        assert_eq!(
            headers
                .get(header::CONTENT_TYPE)
                .and_then(|v| v.to_str().ok()),
            Some("application/json")
        );
        let body =
            axum::body::to_bytes(response.into_body(), 6 * value.len() + 256)
                .await?;
        let decoded: serde_json::Value = serde_json::from_slice(&body)?;
        assert!(
            decoded.get("value").and_then(serde_json::Value::as_str) ==
                Some(value.as_str())
        );
        assert!(decoded.get("pseudonym").is_none());
        Ok(())
    }

    #[test]
    fn reject_ambiguous_or_nested_vault_commands() {
        assert!(matches!(
            serde_json::from_str::<Operation>(
                r#"{"value":"sample","operation":"create"}"#
            ),
            Ok(Operation(OwnerCommand::Create(_)))
        ));
        for input in [
            r#"{"operation":{"recover":null}}"#,
            r#"{"operation":"recover","operation":"delete"}"#,
            r#"{"operation":"create","value":{"nested":"private"}}"#,
            r#"{"operation":"recover","value":null}"#,
            r#"{"operation":"create","value":""}"#,
            r#"{"operation":"delete","revision":0,"reference":"invalid"}"#,
            r#"["recover"]"#,
        ] {
            assert!(serde_json::from_str::<Operation>(input).is_err());
        }
    }

    #[test]
    fn external_purpose_cannot_select_another_sink() {
        for operation in [
            "export",
            "transmit",
            "service_use",
            "model",
            "document_inject",
        ] {
            let input = serde_json::json!({"operation":operation,"reference":Uuid::new_v4().to_string(),"revision":1});
            assert!(serde_json::from_value::<Operation>(input).is_err());
        }
        assert!(
            serde_json::from_str::<Operation>(
                r#"{"operation":"create","value":"example","owner":"other"}"#
            )
            .is_err()
        );
    }
}
