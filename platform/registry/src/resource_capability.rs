//! Operator-approved resource resolver identity and projection contract.

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::capabilities::{
    valid_capability_id, valid_capability_version, valid_workload_alias,
};
use crate::source_schema::valid_sha256;

pub(crate) const RESOURCE_RESOLVER_FIELD: &str = "resource_resolver";

/// A block can select an approved release. The author supplies no execution
/// identity, routing settings, or grant.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ResourceResolverSelection {
    pub(crate) capability_id: String,
    pub(crate) capability_version: String,
}

impl ResourceResolverSelection {
    pub(crate) fn from_step(step: &Value) -> Result<Option<Self>> {
        let Some(value) = step.get(RESOURCE_RESOLVER_FIELD) else {
            return Ok(None);
        };
        ensure!(
            matches!(
                step.get("type").and_then(Value::as_str),
                Some(
                    "inference" |
                        "algorithm" |
                        "sink" |
                        "dbt" |
                        "causal" |
                        "route"
                )
            ),
            "Resource resolver requires a supported GOL execution block"
        );
        let selection = Self::deserialize(value)
            .context("Invalid resource resolver reference")?;
        ensure!(
            valid_capability_id(&selection.capability_id) &&
                valid_capability_version(&selection.capability_version),
            "Invalid resource resolver identity"
        );
        Ok(Some(selection))
    }
}

pub(crate) fn check_resource_resolver_role(
    node: &Value,
    is_step: bool,
) -> Result<()> {
    if is_step {
        ResourceResolverSelection::from_step(node)?;
    } else {
        ensure!(
            node.get(RESOURCE_RESOLVER_FIELD).is_none(),
            "A source cannot select a resource resolver"
        );
    }
    Ok(())
}

/// Exact resolver artifact approved for the query-and-alias protocol.
///
/// The symbol selects a contract. Gateway must still resolve and authorize
/// that symbol against the admitted tenant, pipeline revision, and block.
#[derive(Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ResourceResolverBinding {
    pub(crate) artifact_sha256: String,
    pub(crate) workload_alias: String,
    pub(crate) transfer_symbol: String,
    pub(crate) projection_version: u8,
}

impl ResourceResolverBinding {
    pub(crate) fn validate(&self) -> Result<()> {
        ensure!(
            valid_sha256(&self.artifact_sha256) &&
                valid_workload_alias(&self.workload_alias) &&
                self.projection_version == 1 &&
                valid_symbol_selector(&self.transfer_symbol),
            "Invalid executable resource resolver projection"
        );
        Ok(())
    }
}

fn valid_symbol_selector(value: &str) -> bool {
    if value.len() > 512 {
        return false;
    }
    let Some((module, symbol)) = value.split_once("::") else {
        return false;
    };
    module.split('.').all(valid_gol_name) &&
        symbol.split('.').count() <= 2 &&
        symbol.split('.').all(valid_gol_name)
}

fn valid_gol_name(name: &str) -> bool {
    let mut bytes = name.bytes();
    bytes
        .next()
        .is_some_and(|byte| byte.is_ascii_alphabetic() || byte == b'_') &&
        bytes.all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
}

#[cfg(test)]
mod tests {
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
}
