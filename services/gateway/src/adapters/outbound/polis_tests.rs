use super::*;

#[tokio::test]
async fn rejects_invalid_authority_and_key_at_startup() -> Result<()> {
    let registry =
        galadril_registry::grpc::registry_client("http://127.0.0.1:50053")?;
    for (private, origin, key) in [
        (
            "http://user@127.0.0.1:5225",
            "https://app.example",
            "fixture",
        ),
        (
            "http://127.0.0.1:5225",
            "https://:password@app.example",
            "fixture",
        ),
        (
            "http://127.0.0.1:5225",
            "https://app.example",
            "fixture\ninvalid",
        ),
        ("http://127.0.0.1:5225", "https://app.example", ""),
    ] {
        assert!(
            PolisBroker::new(
                private,
                SecretString::from(key),
                origin,
                registry.clone()
            )
            .is_err()
        );
    }
    PolisBroker::new(
        "http://127.0.0.1:5225",
        SecretString::from("fixture"),
        "https://app.example",
        registry,
    )?;
    Ok(())
}

#[derive(Clone, Default)]
struct Fixture {
    calls: std::sync::Arc<std::sync::Mutex<Vec<(SocketAddr, Method)>>>,
}

async fn identity_fixture(
    axum::extract::State(fixture): axum::extract::State<Fixture>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<SocketAddr>,
    method: Method,
    uri: axum::http::Uri,
    headers: axum::http::HeaderMap,
    body: axum::body::Bytes,
) -> (reqwest::StatusCode, axum::Json<Value>) {
    let failure =
        || (reqwest::StatusCode::BAD_REQUEST, axum::Json(Value::Null));
    if headers
        .get("authorization")
        .and_then(|value| value.to_str().ok()) !=
        Some("Api-Key fixture")
    {
        return failure();
    }
    let Ok(mut calls) = fixture.calls.lock() else {
        return failure();
    };
    calls.push((peer, method.clone()));
    if method == Method::GET &&
        uri.query() == Some("tenant=fixture%26tenant&product=galadril")
    {
        return (
            reqwest::StatusCode::OK,
            axum::Json(json!([
                {"clientID": "saved", "clientSecret": "saved-secret", "name": "owner.example"},
                {"clientID": "other", "clientSecret": "other-secret", "name": "other.example"}
            ])),
        );
    }
    if method == Method::PATCH &&
        uri.query().is_none() &&
        headers
            .get("x-polis-return-connection")
            .and_then(|value| value.to_str().ok()) ==
            Some("true") &&
        serde_json::from_slice::<Value>(&body).ok() ==
            Some(json!({
                "tenant": "fixture&tenant", "product": "galadril", "name": "owner.example",
                "defaultRedirectUrl": "https://app.example/auth/polis/callback",
                "redirectUrl": ["https://app.example/auth/polis/callback"],
                "rawMetadata": "<fixture/>", "clientID": "saved", "clientSecret": "saved-secret"
            }))
    {
        return (
            reqwest::StatusCode::OK,
            axum::Json(json!({"clientID": "saved"})),
        );
    }
    failure()
}

#[tokio::test]
async fn reconfiguration_keeps_tenant_and_saved_identity_on_one_connection()
-> Result<()> {
    let fixture = Fixture::default();
    let app = axum::Router::new()
        .route("/api/v1/sso", axum::routing::any(identity_fixture))
        .with_state(fixture.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let private = format!("http://{}", listener.local_addr()?);
    let server = tokio::spawn(async move {
        axum::serve(
            listener,
            app.into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
    });
    let broker = PolisBroker::new(
        &private,
        SecretString::from("fixture"),
        "https://app.example",
        galadril_registry::grpc::registry_client("http://127.0.0.1:50053")?,
    )?;
    assert!(broker.authorization_header()?.is_sensitive());
    let input: ConnectionInput = serde_json::from_value(json!({
        "domain": "owner.example", "saml_metadata": "<fixture/>"
    }))?;
    let result = broker
        .configure("fixture&tenant", &input, Some("saved"))
        .await;
    server.abort();
    assert_eq!(result?, "saved");
    let calls = fixture
        .calls
        .lock()
        .map_err(|_| anyhow::anyhow!("Fixture calls lock poisoned"))?;
    let [(listed_peer, list), (updated_peer, update)] = calls.as_slice()
    else {
        anyhow::bail!("Expected one inventory read and one update");
    };
    assert_eq!(
        (*list == Method::GET, *update == Method::PATCH),
        (true, true)
    );
    assert_eq!(listed_peer, updated_peer);
    Ok(())
}

#[test]
fn oidc_creation_serializes_the_management_contract() -> Result<()> {
    let body = ManagementConfiguration {
        tenant: "fixture",
        product: "galadril",
        name: "owner.example",
        default_redirect_url: "https://app.example/auth/polis/callback",
        redirect_url: ["https://app.example/auth/polis/callback"],
        provider: ProviderConfiguration::Oidc {
            oidc_client_id: Cow::Borrowed("oidc-fixture"),
            oidc_client_secret: Cow::Borrowed("oidc-secret"),
            oidc_metadata: json!({"issuer": "https://idp.example"}),
        },
        connection: None,
    };
    assert_eq!(
        serde_json::to_value(body)?,
        json!({
            "tenant": "fixture", "product": "galadril", "name": "owner.example",
            "defaultRedirectUrl": "https://app.example/auth/polis/callback",
            "redirectUrl": ["https://app.example/auth/polis/callback"],
            "oidcClientId": "oidc-fixture", "oidcClientSecret": "oidc-secret",
            "oidcMetadata": {"issuer": "https://idp.example"}
        })
    );
    Ok(())
}
