//! Regression contracts for the private email bridge.

#[path = "../src/application/ports/email.rs"]
pub mod email_port;
mod application {
    pub mod ports {
        pub use crate::email_port as email;
    }
}

#[expect(
    dead_code,
    reason = "Standalone boundary tests cover policy without starting the production bridge"
)]
#[path = "../src/adapters/outbound/utils.rs"]
mod utils;

#[path = "../src/adapters/inbound/resource_policy.rs"]
mod resource_policy;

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
    use email_port::EmailService;
    use serde_json::{Value, json};

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let server = tokio::spawn(async move {
        let app = Router::new().route("/operation", post(|headers: HeaderMap, Json(request): Json<Value>| async move {
            let required = |name| headers.get(name).and_then(|value| value.to_str().ok());
            Json(json!({
                "tenant": required("x-utils-tenant"),
                "user": required("x-utils-user"),
                "delegated": required("x-utils-delegated"),
                "operation": request.get("operation"),
                "bridge_authenticated": required("x-utils-key") == Some("x".repeat(48).as_str()),
            }))
        }));
        axum::serve(listener, app).await
    });
    let client = utils::UtilsClient::new(
        &endpoint,
        secrecy::SecretString::from("x".repeat(48)),
    )?;
    let request = json!({"operation":"accounts", "tenant":"other", "user":"untrusted", "delegated":true});

    let response = client.operation("tenant-a", "reader", &request).await;
    server.abort();
    assert_eq!(
        response?,
        json!({"tenant":"tenant-a", "user":"reader", "delegated":"false", "operation":"accounts", "bridge_authenticated":true})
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
            utils::UtilsClient::new(
                url,
                secrecy::SecretString::from("x".repeat(48))
            )
            .is_err()
        );
    }
    assert!(
        utils::UtilsClient::new(
            "http://127.0.0.1:8095",
            secrecy::SecretString::from("x".repeat(48))
        )
        .is_ok()
    );
}

#[test]
fn email_rejection_retains_its_client_error_code_through_context() {
    use anyhow::Context as _;
    use email_port::EmailRejection;

    let result: anyhow::Result<()> = Err(EmailRejection::TlsFailed.into());
    let error = result.context("Email request failed").err();
    assert_eq!(
        error
            .as_ref()
            .and_then(|error| error.downcast_ref::<EmailRejection>())
            .map(|rejection| rejection.code()),
        Some("TLS_FAILED")
    );
}
