//! Regression contracts for the private extension bridge.

#[path = "../src/application/ports/extension.rs"]
pub mod extension_port;
mod application {
    pub mod ports {
        pub use crate::extension_port as extension;
    }
}

#[expect(
    dead_code,
    reason = "Standalone boundary tests cover policy without starting the production bridge"
)]
#[path = "../src/adapters/outbound/extension.rs"]
mod extension;

#[path = "../src/adapters/inbound/resource_policy.rs"]
mod resource_policy;

#[test]
fn operator_routes_callbacks_by_credential_and_operations_by_tenant_release()
-> anyhow::Result<()> {
    use std::sync::Arc;

    use extension_port::ExtensionServices;

    let first_key = "a".repeat(32);
    let second_key = "b".repeat(32);
    let actor_a = r#"{"tenant":"tenant-a","user":"operator"}"#;
    let actor_b = r#"{"tenant":"tenant-b","user":"operator"}"#;
    let build = |secret: &str, actor: &str| {
        extension::ExtensionClient::fixture_for(
            "http://127.0.0.1:8095",
            secrecy::SecretString::from(secret.to_owned()),
            actor,
        )
    };
    let services = ExtensionServices::new(vec![
        Arc::new(build(&first_key, actor_a)?),
        Arc::new(build(&second_key, actor_b)?),
    ])?;
    let first = services
        .by_credential(&first_key)
        .ok_or_else(|| anyhow::anyhow!("first callback unavailable"))?;
    assert!(first.binding().represents("tenant-a", "operator"));
    let selected = services
        .for_release("tenant-b", "fixture.observe", "1")
        .ok_or_else(|| anyhow::anyhow!("second tenant release unavailable"))?;
    assert!(selected.authenticates(&second_key));
    assert!(selected.binding().permits_action("rotate"));
    assert!(!selected.binding().permits_read("rotate"));
    assert!(selected.binding().permits_read("accounts"));
    assert!(!selected.binding().permits_action("unregistered"));
    assert!(services.by_credential("invalid").is_none());
    assert!(
        services
            .for_release("tenant-b", "fixture.observe", "2")
            .is_none()
    );
    let duplicate_key = ExtensionServices::new(vec![
        Arc::new(build(&first_key, actor_a)?),
        Arc::new(build(&first_key, actor_b)?),
    ])?;
    assert!(duplicate_key.by_credential(&first_key).is_none());
    assert!(
        ExtensionServices::new(vec![
            Arc::new(build(&first_key, actor_a)?),
            Arc::new(build(&second_key, actor_a)?),
        ])
        .is_err()
    );
    Ok(())
}

fn resource_catalog() -> serde_json::Value {
    serde_json::json!({
        "fixture.input.watch": {"x-galadril-resource-binding": {
            "version": 1, "resource": "fixture_resource",
            "operation": {"kind": "select", "parameter": "selected"}
        }},
        "fixture.output.send": {"x-galadril-resource-binding": {
            "version": 1, "resource": "fixture_resource",
            "operation": {"kind": "execute", "parameter": "sender", "mode": "strategy"}
        }},
        "fixture.algorithm.review": {"x-galadril-resource-binding": {
            "version": 1, "resource": "fixture_resource",
            "operation": {"kind": "decide"}
        }}
    })
}

#[test]
fn matching_source_requires_exact_resource_account_and_catalog_version() {
    use serde_json::json;

    let catalog = resource_catalog();
    let lookup = |id: &str, version: Option<&str>| {
        (version == Some("1.2.0"))
            .then(|| catalog.get(id))
            .flatten()
    };
    let definition = |id, version, account| {
        json!({"sources":[{
            "capability_id":id, "capability_version":version, "selected":account,
        }]})
    };
    let input = "fixture.input.watch";
    let resource = "fixture_resource";
    let account = "resource-a";
    let published = definition(input, Some("1.2.0"), account);
    assert!(resource_policy::selects(
        &published, resource, account, lookup
    ));
    assert!(!resource_policy::selects(
        &published,
        resource,
        "resource-b",
        lookup
    ));
    assert!(!resource_policy::selects(
        &published,
        "other_resource",
        account,
        lookup
    ));
    for (id, version) in [
        (input, Some("2.0.0")),
        (input, None),
        ("fixture.output.send", Some("1.2.0")),
        ("fixture.algorithm.review", Some("1.2.0")),
    ] {
        assert!(!resource_policy::selects(
            &definition(id, version, account),
            resource,
            account,
            lookup
        ));
    }
}

#[tokio::test]
async fn connection_operations_send_only_the_authenticated_actor()
-> anyhow::Result<()> {
    use axum::http::HeaderMap;
    use axum::routing::post;
    use axum::{Json, Router};
    use base64::Engine as _;
    use base64::engine::general_purpose::URL_SAFE_NO_PAD;
    use extension_port::ExtensionService;
    use galadril_registry::domain::marketplace::InstallationValues;
    use serde_json::{Value, json};

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let server = tokio::spawn(async move {
        let app = Router::new().route("/operation", post(|headers: HeaderMap, Json(request): Json<Value>| async move {
            let required = |name| headers.get(name).and_then(|value| value.to_str().ok());
            let installation = required("x-extension-installation")
                .and_then(|value| URL_SAFE_NO_PAD.decode(value).ok())
                .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok());
            Json(json!({
                "tenant": required("x-extension-tenant"),
                "user": required("x-extension-user"),
                "delegated": required("x-extension-delegated"),
                "operation": request.get("operation"),
                "installation": installation,
                "installation_in_body": request.get("installation").is_some(),
                "bridge_authenticated": required("x-extension-key") == Some("x".repeat(48).as_str()),
            }))
        }));
        axum::serve(listener, app).await
    });
    let client = extension::ExtensionClient::fixture_for(
        &endpoint,
        secrecy::SecretString::from("x".repeat(48)),
        r#"{"tenant":"tenant-a","user":"reader"}"#,
    )?;
    let request = json!({"operation":"accounts", "tenant":"other", "user":"untrusted", "delegated":true});
    let forged = json!({"operation":"accounts", "installation":{"batch":999}});
    let approved = InstallationValues::parse(r#"{"batch":2}"#)?;

    assert!(
        client
            .operation("other", "reader", &request, None)
            .await
            .is_err()
    );
    assert!(
        client
            .operation("tenant-a", "reader", &forged, None)
            .await
            .is_err()
    );
    let response = client
        .operation("tenant-a", "reader", &request, Some(&approved))
        .await;
    server.abort();
    assert_eq!(
        response?,
        json!({"tenant":"tenant-a", "user":"reader", "delegated":"false", "operation":"accounts", "bridge_authenticated":true,"installation":{"batch":2},"installation_in_body":false})
    );
    Ok(())
}

#[test]
fn deployment_urls_cannot_carry_credentials_or_change_request_path() {
    for url in [
        "https://user:password@example.org",
        "https://example.org?token=secret",
        "file:///tmp/mail",
        "https://example.org/operation",
    ] {
        assert!(
            extension::ExtensionClient::fixture_for(
                url,
                secrecy::SecretString::from("x".repeat(48)),
                r#"{"tenant":"tenant-a","user":"reader"}"#
            )
            .is_err()
        );
    }
    assert!(
        extension::ExtensionClient::fixture_for(
            "http://127.0.0.1:8095",
            secrecy::SecretString::from("x".repeat(48)),
            r#"{"tenant":"tenant-a","user":"reader"}"#
        )
        .is_ok()
    );
}

#[test]
fn extension_rejection_retains_its_client_error_code_through_context() {
    use anyhow::Context as _;
    use extension_port::ExtensionRejection;

    let result: anyhow::Result<()> = Err(ExtensionRejection::TlsFailed.into());
    let error = result.context("Extension request failed").err();
    assert_eq!(
        error
            .as_ref()
            .and_then(|error| error.downcast_ref::<ExtensionRejection>())
            .map(|rejection| rejection.code()),
        Some("TLS_FAILED")
    );
}

#[test]
fn operator_configuration_is_confined_to_read_only_mounts() {
    for invalid in [
        "/etc/passwd",
        "./extension-services.json",
        "/etc/galadril/../extension-services.json",
    ] {
        assert!(extension::configuration_file(invalid).is_err());
    }
    for approved in [
        "/etc/galadril/extension-services.json",
        "/run/galadril-extension-services/extension-services.json",
    ] {
        assert_eq!(
            extension::configuration_file(approved).ok(),
            Some(std::path::Path::new(approved))
        );
    }
}

#[test]
fn credentials_require_an_exact_operator_origin_and_slot() -> anyhow::Result<()>
{
    let origin = "http://127.0.0.1:8095";
    for rejected in [
        "http://127.0.0.1:8096",
        "http://127.0.0.1:8095/path",
        "http://127.0.0.1:8095@other",
    ] {
        assert!(
            extension::credential_file(0, rejected, Some(origin)).is_err()
        );
    }
    assert!(extension::credential_file(0, origin, None).is_err());
    assert!(extension::credential_file(32, origin, Some(origin)).is_err());
    assert_eq!(
        extension::credential_file(0, origin, Some(origin))?,
        std::path::Path::new("/run/galadril-extension-keys/0/service-key")
    );
    Ok(())
}

#[test]
fn connector_grants_are_exact_and_disabled_by_default() -> anyhow::Result<()> {
    use extension_port::{CredentialGrant, ServiceBinding};
    use serde_json::json;

    let grant = json!({
        "installation_id": "bee44112-2646-4bc8-ac87-ebd615cdf540",
        "workspace_id": "bee44112-2646-4bc8-ac87-ebd615cdf541",
        "resource_id": "bee44112-2646-4bc8-ac87-ebd615cdf542",
        "operation": "collect",
        "destination": "sensor.example:443",
        "slot": "access",
    });
    let config = json!({
        "protocol": 1, "capability": "fixture.observe", "version": "1",
        "resource": "resource", "group": "samples", "issuer": "service:fixture",
        "allowed_actions": [], "read_actions": [],
        "actor": {"tenant":"tenant-a","user":"operator"},
    });
    let parse =
        |value| serde_json::from_value::<ServiceBinding>(value)?.validate();
    assert!(!parse(config.clone())?.uses_credentials());
    let mut missing_region = config.clone();
    if let Some(fields) = missing_region.as_object_mut() {
        fields.insert("credential_grants".into(), json!([grant]));
    }
    assert!(parse(missing_region).is_err());
    let with_grants = |grants| {
        let mut settings = config.clone();
        if let Some(fields) = settings.as_object_mut() {
            fields.insert("workload_region".into(), json!("Europe"));
            fields.insert("credential_grants".into(), grants);
        }
        parse(settings)
    };
    let pinned = with_grants(json!([grant]))?;
    assert!(pinned.uses_credentials());
    assert_eq!(pinned.workload_region(), Some("Europe"));
    assert!(pinned.permits_credential(&serde_json::from_value::<
        CredentialGrant,
    >(grant.clone())?));
    for (field, replacement) in [
        ("installation_id", "bee44112-2646-4bc8-ac87-ebd615cdf543"),
        ("workspace_id", "bee44112-2646-4bc8-ac87-ebd615cdf543"),
        ("resource_id", "bee44112-2646-4bc8-ac87-ebd615cdf543"),
        ("slot", "other"),
        ("operation", "submit"),
        ("destination", "other.example:443"),
    ] {
        let mut changed = grant.clone();
        if let Some(fields) = changed.as_object_mut() {
            fields.insert(field.into(), json!(replacement));
        }
        assert!(!pinned.permits_credential(&serde_json::from_value(changed)?));
    }
    assert!(with_grants(json!([grant, grant])).is_err());
    for destination in [
        "localhost:443",
        "127.0.0.1:443",
        "*.example:443",
        "sensor.example",
        "sensor.example:0",
        "sensor.example:0443",
        "sensor.example:443/path",
        "other@sensor.example:443",
    ] {
        let mut invalid = grant.clone();
        if let Some(fields) = invalid.as_object_mut() {
            fields.insert("destination".into(), json!(destination));
        }
        assert!(with_grants(json!([invalid])).is_err());
    }
    Ok(())
}
