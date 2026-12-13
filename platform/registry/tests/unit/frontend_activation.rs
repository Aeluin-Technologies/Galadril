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

fn business_context() -> serde_json::Value {
    json!({
        "version": 1, "ontology_id": "fixture.assets", "roots": ["Asset"],
        "relations": ["Assignment"], "documents": true, "max_nodes": 12,
        "vault": [{"slot":"token","kind":"credential","purposes":["service_use"]}]
    })
}

fn with_context(context: &serde_json::Value) -> serde_json::Value {
    json!({
        "version": 1,
        "entries": [{"id":"inventory","kind":"page","title":"Inventory"}],
        "actions": [], "permission": "view", "business_context": context
    })
}

#[test]
fn business_context_is_bound_to_the_activated_release() -> Result<()> {
    let id = "fixture.algorithm.render";
    let version = "1.0.0";
    let catalog = |context: serde_json::Value| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
            "capabilities": [{
                "capability_id": id, "capability_version": version,
                "capability_binding": {
                    "artifact_sha256": "a".repeat(64), "projection_version": 1,
                    "input_path": "data", "output_key": "output"
                },
                "frontend": with_context(&context)
            }]
        }))?)
    };
    let approved = catalog(business_context())?;
    let releases = approved.for_tenant("tenant_a");
    let release = releases
        .approvals
        .get(id)
        .and_then(|versions| versions.get(version))
        .context("Missing approval")?;
    let activation = CapabilityActivation {
        revision: Uuid::new_v4(),
        binding: ActivationBinding::Fingerprint {
            release_sha256: release.digest,
        },
        active: true,
        installation: None,
        dependency_pins: BTreeMap::new(),
    };
    let current = CapabilityActivations::from([(
        id.into(),
        BTreeMap::from([(version.into(), activation)]),
    )]);
    let decision = releases.resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Active);
    let descriptor = crate::domain::frontend::FrontendDescriptor::parse(
        decision
            .frontend_json
            .context("Missing frontend approval")?,
    )?;
    let context = descriptor.business_context().context("Missing context")?;
    assert_eq!(context.ontology_id, "fixture.assets");
    assert_eq!(
        context
            .vault
            .first()
            .context("Missing slot")?
            .retention_days,
        30
    );

    let mut changed = business_context();
    *changed
        .pointer_mut("/vault/0/purposes")
        .context("Missing purposes")? = json!(["model"]);
    let changed = catalog(changed)?;
    let decision =
        changed
            .for_tenant("tenant_a")
            .resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Unapproved);
    assert!(decision.frontend_json.is_none());
    Ok(())
}

#[test]
fn business_context_rejects_unscoped_or_ambiguous_declarations() -> Result<()>
{
    for (path, invalid) in [
        ("/version", json!(true)),
        ("/ontology_id", json!("bad..module")),
        ("/roots", json!([])),
        ("/roots", json!(["Asset", "Asset"])),
        ("/relations", json!(["Asset"])),
        ("/relations", json!(["foreign.Assignment"])),
        ("/documents", json!(1)),
        ("/max_nodes", json!(0)),
        ("/max_nodes", json!(65)),
        ("/vault/0/slot", json!("tenant_id")),
        ("/vault/0/kind", json!("unknown")),
        ("/vault/0/purposes", json!([])),
        ("/vault/0/purposes", json!(["export", "export"])),
        ("/vault/0/purposes", json!(["unknown"])),
        (
            "/vault/0",
            json!({"slot":"token","kind":"secret","purposes":["create"],"retention_days":366}),
        ),
        (
            "/vault/0",
            json!({"slot":"token","kind":"secret","purposes":["create"],"value":"forbidden"}),
        ),
    ] {
        let mut context = business_context();
        *context.pointer_mut(path).context("Missing fixture field")? = invalid;
        assert!(
            crate::domain::frontend::FrontendDescriptor::parse(
                &with_context(&context).to_string()
            )
            .is_err(),
            "{path}"
        );
    }
    Ok(())
}
