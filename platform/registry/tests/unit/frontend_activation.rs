//! A legacy algorithm activation cannot approve a new frontend payload.

use std::collections::BTreeMap;

use anyhow::{Context, Result};
use serde_json::json;
use uuid::Uuid;

use super::{
    ActivationBinding, CapabilityActivation, CapabilityActivations,
    CapabilityState,
};
use crate::domain::capabilities::{
    ExecutableBinding, ExecutableCapabilityCatalog,
};

#[test]
fn legacy_pin_only_remains_valid_without_a_frontend() -> Result<()> {
    let id = "fixture.algorithm.render";
    let version = "1.0.0";
    let mut approval = json!({
        "capability_id": id,
        "capability_version": version,
        "capability_binding": {
            "artifact_sha256": "a".repeat(64), "projection_version": 1,
            "input_path": "data", "output_key": "output"
        }
    });
    let catalog = |approval: &serde_json::Value| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
            "capabilities": [approval]
        }))?)
    };
    let original = catalog(&approval)?;
    let original = original.for_tenant("tenant_a");
    let release = original
        .approvals
        .get(id)
        .and_then(|versions| versions.get(version))
        .context("Missing approved algorithm")?;
    let ExecutableBinding::Algorithm(algorithm) = &release.binding else {
        anyhow::bail!("Expected an approved algorithm");
    };
    let activation = CapabilityActivation {
        revision: Uuid::new_v4(),
        binding: ActivationBinding::LegacyAlgorithm(algorithm.clone()),
        active: true,
        installation: None,
        dependency_pins: BTreeMap::new(),
    };
    let current = CapabilityActivations::from([(
        id.into(),
        BTreeMap::from([(version.into(), activation)]),
    )]);
    let decision = original.resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Active);
    assert!(decision.frontend_json.is_none());

    approval
        .as_object_mut()
        .context("Missing approval")?
        .insert(
            "frontend".into(),
            json!({
                "version": 1,
                "entries": [{"id":"configuration","kind":"settings","title":"Configure"}],
                "actions": [],
                "permission": "view"
            }),
        );
    let changed = catalog(&approval)?;
    let decision =
        changed
            .for_tenant("tenant_a")
            .resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Unapproved);
    assert!(decision.binding.is_none());
    assert!(decision.frontend_json.is_none());
    Ok(())
}
