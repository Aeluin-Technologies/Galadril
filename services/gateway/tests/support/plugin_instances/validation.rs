use serde_json::json;

use super::super::{Query, Result, Uuid, canonical_id, page_size};

#[test]
fn context_requests_cannot_supply_scope_or_grants() {
    let id = Uuid::new_v4().to_string();
    for key in [
        "tenant_id",
        "owner_id",
        "installation_id",
        "roles",
        "permission",
        "sql",
        "url",
    ] {
        let request = json!({"operation":"model_context","instance_id":id,(key): "injected"});
        assert!(serde_json::from_value::<Query>(request).is_err());
    }
    assert!(
        serde_json::from_value::<Query>(
            json!({"operation":"model_context","instance_id":id})
        )
        .is_ok()
    );
}

#[test]
fn limits_and_identifiers_fail_closed() -> Result<()> {
    for value in [
        "",
        "not-an-id",
        &Uuid::nil().to_string(),
        &Uuid::new_v4().simple().to_string(),
    ] {
        assert!(canonical_id(value).is_err());
    }
    for capacity in 1..=64 {
        assert_eq!(page_size(None, capacity)?, u16::from(capacity));
        assert!(page_size(Some(0), capacity).is_err());
        assert!(page_size(Some(u16::from(capacity) + 1), capacity).is_err());
    }
    Ok(())
}
