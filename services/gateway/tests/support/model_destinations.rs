//! Every address must be authorized independently of the DNS label.
use super::*;

#[test]
fn private_routes_cannot_widen_to_related_tenants_or_rebound_answers()
-> Result<()> {
    let host = "models.example.org";
    let http = ModelHttp::new(
        None,
        None,
        Some(
            r#"[{"tenant":"a","host":"models.example.org","port":443,"address":"10.37.1.2"}]"#,
        ),
    )?;
    assert!(http.allowed("a", host, "10.37.1.2:443".parse()?));
    assert!(!http.allowed("b", host, "10.37.1.2:443".parse()?));
    for ip in [
        "10.37.1.3:443",
        "10.37.1.2:8443",
        "1.1.1.1:443",
        "[::1]:443",
        "169.254.169.254:443",
    ] {
        assert!(!http.allowed("a", host, ip.parse()?));
    }
    for ip in [
        "10.37.1.2:443",
        "[::ffff:10.37.1.2]:443",
        "127.0.0.1:443",
        "[::1]:443",
        "169.254.169.254:443",
        "168.63.129.16:443",
        "[fd00:ec2::254]:443",
    ] {
        assert!(!http.allowed("a", "other.example.org", ip.parse()?));
    }
    Ok(())
}

#[test]
fn private_routes_cannot_override_public_tls_or_use_metadata() -> Result<()> {
    for address in ["169.254.169.254", "1.1.1.1", "127.0.0.1", "fd00:ec2::254"]
    {
        let routes = json!([{"host":"models.example.org","tenant":"a","port":443,"address":address}]);
        assert!(
            ModelHttp::new(None, None, Some(&routes.to_string())).is_err()
        );
    }
    let invalid = json!([{"host":"models.example.org","tenant":"a","port":443,"address":"10.1.1.2","ca_pem":"invalid"}]);
    assert!(ModelHttp::new(None, None, Some(&invalid.to_string())).is_err());
    Ok(())
}

#[test]
fn reflected_authentication_is_rejected_after_json_decoding() {
    let output = json!({"nested":[{"result":"hello\"with quotes"}]});
    assert!(reflected(&output, Authentication::ApiKey, "hello\"with"));
    let basic = json!({"text":"Basic dXNlcjpwYXNz"});
    assert!(reflected(&basic, Authentication::Basic, "user:pass"));
    assert!(reflected(
        &json!({"pass":true}),
        Authentication::Basic,
        "user:pass"
    ));
    assert!(!reflected(&basic, Authentication::Bearer, "opaque"));
}

#[test]
fn worker_targets_never_receive_connection_coordinates() -> Result<()> {
    use galadril_registry::domain::models::ExecutionTarget;

    use crate::application::usecases::control_plane::models::execution::worker_target;
    let target = ExecutionTarget::Remote {
        connection: ProviderConnection {
            id: "external".into(),
            provider: "provider".into(),
            protocol: "openai_chat".into(),
            endpoint: "https://models.example.org".into(),
            auth: Authentication::Bearer,
            credential: uuid::Uuid::new_v4().to_string(),
        },
    };
    assert_eq!(worker_target(&target)?, json!({"kind":"remote"}));
    Ok(())
}

#[test]
fn token_and_cost_reports_preserve_missing_units() {
    let report = meter(
        &json!({"usage":{"total_tokens":12,"cost":0.08,"currency":"EUR"}}),
    );
    assert_eq!(report.tokens, Some(12));
    assert_eq!(report.cost, Some(0.08));
    assert_eq!(report.currency.as_deref(), Some("EUR"));
    let incomplete = meter(
        &json!({"usage":{"cost":1.0},"meta":{"tokens":{"input_tokens":11,"output_tokens":2}}}),
    );
    assert_eq!(incomplete.tokens, Some(13));
    assert_eq!(incomplete.cost, None);
}
