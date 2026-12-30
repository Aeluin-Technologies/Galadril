//! Archive admission for the SDK scientific extension on isolated proposals.

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;

use super::{
    Capability, CapabilityKind, ContractMode, Execution, Manifest, StepKind,
    Target, valid_capability_id,
};
use crate::domain::resource_capability::valid_gol_name;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Contract {
    #[serde(rename = "operation")]
    _operation: Operation,
    ontology_id: String,
    target: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Operation {
    Identify,
    Read,
    Validate,
    Compile,
    Export,
    Model,
    Solve,
    Estimate,
    Calibrate,
    Causal,
    Forecast,
    Simulate,
    Scenario,
    Optimize,
    Experiment,
    Diagnose,
    Contribute,
    Certify,
    Verify,
}

fn closed_object(schema: &Value) -> bool {
    schema.get("type").and_then(Value::as_str) == Some("object") &&
        schema.get("additionalProperties") == Some(&Value::Bool(false))
}

pub(super) fn validate(
    item: &Capability,
    manifest: &Manifest,
) -> Result<Option<String>> {
    let schema = &item.parameters_schema;
    let Some(annotation) = schema.get("x-galadril-science") else {
        return Ok(None);
    };
    let contract = Contract::deserialize(annotation)
        .context("Invalid scientific contract")?;
    ensure!(
        valid_capability_id(&contract.ontology_id) &&
            !contract.ontology_id.contains('-') &&
            valid_gol_name(&contract.target) &&
            contract.target.len() <= 128,
        "Invalid scientific target"
    );
    ensure!(
        item.kind == CapabilityKind::Algorithm &&
            item.step_type == Some(StepKind::Algorithm) &&
            item.targets == [Target::Pipeline] &&
            item.plugin_id.is_some() &&
            item.plugin_version.is_some() &&
            !matches!(item.execution, Some(Execution::Declared)) &&
            item.model_class.is_none() &&
            closed_object(schema) &&
            schema.as_object().is_some_and(|fields| fields.len() == 3),
        "Expected an isolated scientific algorithm"
    );
    let binding = manifest
        .bindings
        .get(&item.id)
        .context("Missing scientific binding")?;
    ensure!(
        binding.proposal.is_some() &&
            binding.proposal_schema.as_ref().is_some_and(closed_object) &&
            binding.pipeline.is_none() &&
            binding.scribe.is_none() &&
            binding.mcp_provider.is_none() &&
            binding.mcp.is_none() &&
            binding.model.is_none() &&
            binding.skill.is_none() &&
            binding.service.is_none(),
        "Expected an isolated scientific proposal"
    );
    let mut owners = manifest.ontologies.iter().filter_map(|package| {
        package
            .contracts
            .get(&item.id)
            .map(|entry| (package, entry))
    });
    let (package, entry) = owners
        .next()
        .context("Missing scientific ontology contract")?;
    let key = format!("{}::{}", contract.ontology_id, contract.target);
    ensure!(
        owners.next().is_none() &&
            package.id == contract.ontology_id &&
            matches!(entry.mode, Some(ContractMode::Required)) &&
            entry.targets == [key.as_str()] &&
            package.requires_plugins.iter().all(|(plugin, version)| {
                manifest.requires.get(plugin) == Some(version)
            }),
        "Scientific transfer contract mismatch"
    );
    Ok(Some(key))
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use anyhow::Result;

    use crate::domain::plugin_manifest::validate_manifest;

    const MANIFEST: &str =
        include_str!("../../../../plugin_sdk/examples/science/plugin.json");
    const SOURCE: &str =
        include_str!("../../../../plugin_sdk/examples/science/weather.gol");

    #[test]
    fn scientific_projection_matches_the_sdk_fixture() -> Result<()> {
        let files = BTreeMap::from([("weather.gol".into(), SOURCE.into())]);
        let manifest = validate_manifest(MANIFEST, &files)?;
        assert_eq!(
            manifest
                .scientific_anchors
                .get("weather.forecast")
                .map(String::as_str),
            Some("weather.core::Forecast")
        );
        for (old, new) in [
            ("\"forecast\"", "\"execute\""),
            ("\"forecast\"", "\"forecast\", \"url\": \"endpoint\""),
            ("weather.core::Forecast", "weather.core::Other"),
            ("\"required\", \"targets\"", "\"optional\", \"targets\""),
            ("\"proposal\":", "\"pipeline\":"),
            (
                "\"additionalProperties\": false",
                "\"additionalProperties\": true",
            ),
            ("\"targets\": [\"pipeline\"]", "\"targets\": [\"scribe\"]"),
        ] {
            let modified = MANIFEST.replacen(old, new, 1);
            assert_ne!(modified, MANIFEST);
            assert!(validate_manifest(&modified, &files).is_err());
        }
        Ok(())
    }
}
