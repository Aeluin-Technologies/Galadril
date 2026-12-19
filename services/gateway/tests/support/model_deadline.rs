//! An acknowledgement identifies exactly one live effect.
use super::*;

#[test]
fn effect_window_rejects_repeated_and_incomplete_pairs() -> anyhow::Result<()>
{
    let mut headers = axum::http::HeaderMap::new();
    assert!(window(&headers)?.1.is_none());
    headers.insert(
        DEADLINE,
        (chrono::Utc::now().timestamp_millis() + 60_000)
            .to_string()
            .parse()?,
    );
    assert!(window(&headers).is_err());
    let id = uuid::Uuid::new_v4().simple().to_string();
    headers.insert(REQUEST_ID, id.parse()?);
    let (timeout, ack) = window(&headers)?;
    assert_eq!(ack, Some(id.parse()?));
    assert!(
        timeout.saturating_duration_since(tokio::time::Instant::now()) <=
            std::time::Duration::from_secs(20)
    );
    headers.append(REQUEST_ID, id.parse()?);
    assert!(window(&headers).is_err());
    headers.remove(REQUEST_ID);
    headers.insert(REQUEST_ID, id.parse()?);
    headers.insert(DEADLINE, "1000000000000".parse()?);
    assert!(window(&headers).is_err());
    Ok(())
}

#[test]
fn explicit_null_secret_cannot_turn_a_rotation_into_revocation()
-> anyhow::Result<()> {
    let template = serde_json::json!({
        "platform":false,"connection":{"id":"tenant","protocol":"openai_chat","provider":"example",
        "endpoint":"https://model.example.org/v1","credential":uuid::Uuid::new_v4().to_string(),"auth":"bearer"},
        "expected_revision":1
    });
    let _ = serde_json::from_value::<CredentialCommand>(template.clone())?;
    for key in ["secret", "expected_revision", "expires_at"] {
        let mut candidate = template.clone();
        candidate
            .as_object_mut()
            .context("Missing message")?
            .insert(key.to_owned(), Value::Null);
        assert!(
            serde_json::from_value::<CredentialCommand>(candidate).is_err()
        );
    }
    Ok(())
}
