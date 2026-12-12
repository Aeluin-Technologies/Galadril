use serde_json::json;

use super::*;

#[test]
fn only_a_separate_execution_role_can_select_a_resolver() -> Result<()> {
    let selection = json!({
        "capability_id": "fixtures.resource.search",
        "capability_version": "1.0.0",
    });
    let eligible =
        json!({"type": "algorithm", "resource_resolver": selection});
    assert!(ResourceResolverSelection::from_step(&eligible)?.is_some());
    assert!(
        ResourceResolverSelection::from_step(&json!({"type": "resolve"}))?
            .is_none()
    );
    assert!(
        ResourceResolverSelection::from_step(
            &json!({"type": "resolve", "resource_resolver": selection})
        )
        .is_err()
    );
    assert!(check_resource_resolver_role(&eligible, false).is_err());
    assert!(
        ResourceResolverSelection::from_step(&json!({
            "type": "algorithm",
            "resource_resolver": {
                "capability_id": "fixtures.resource.search",
                "capability_version": "1.0.0",
                "transfer_symbol": "other::Target",
            }
        }))
        .is_err()
    );
    Ok(())
}
