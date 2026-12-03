//! Tenant-approved mappings from verified provider claims to Gateway roles.

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct FederationMapping {
    pub external_group: String,
    pub role_name: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct FederationConfig {
    pub connection_id: String,
    #[serde(default = "default_claim")]
    pub claim: String,
    #[serde(default)]
    pub mappings: Vec<FederationMapping>,
    #[serde(default)]
    pub enabled: bool,
}

fn default_claim() -> String {
    "raw.groups".to_owned()
}

impl FederationConfig {
    /// Bounds provider-controlled values before they reach authorization
    /// storage.
    ///
    /// # Errors
    ///
    /// Returns an error if the connection, claim path, or role mapping
    /// violates the federation input constraints.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            !self.connection_id.is_empty() &&
                self.connection_id.len() <= 2048 &&
                !self.connection_id.chars().any(char::is_control),
            "Choose a valid sign-in connection"
        );
        ensure!(
            !self.claim.is_empty() &&
                self.claim.len() <= 128 &&
                self.claim.split('.').count() <= 4 &&
                self.claim.split('.').all(|part| !part.is_empty() &&
                    part.bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() ||
                            matches!(byte, b'_' | b'-'))),
            "Choose a valid groups or roles claim"
        );
        ensure!(
            self.mappings.len() <= 64 &&
                (!self.enabled || !self.mappings.is_empty()),
            "Configure between 1 and 64 group mappings before enabling synchronization"
        );
        for mapping in &self.mappings {
            ensure!(
                !mapping.external_group.is_empty() &&
                    mapping.external_group.len() <= 256 &&
                    !mapping.external_group.chars().any(char::is_control),
                "External group names must contain between 1 and 256 printable characters"
            );
            let role = &mapping.role_name;
            ensure!(
                !role.is_empty() &&
                    role.len() <= 64 &&
                    role.bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() ||
                            matches!(byte, b'_' | b'-')),
                "Choose a role belonging to this organization"
            );
            ensure!(
                !["admin", "administrator", "owner", "organization_admin"]
                    .iter()
                    .any(|reserved| role.eq_ignore_ascii_case(reserved)),
                "Organization administrator roles cannot be assigned by identity-provider synchronization"
            );
        }
        Ok(())
    }

    /// Resolves explicitly mapped roles from verified provider userinfo.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid configuration or malformed configured
    /// claims.
    pub fn desired_roles(&self, profile: &Value) -> Result<Vec<&str>> {
        self.validate()?;

        if !self.enabled {
            return Ok(Vec::new());
        }
        let claim = self
            .claim
            .split('.')
            .try_fold(profile, Value::get)
            .and_then(Value::as_array)
            .ok_or_else(|| anyhow::anyhow!("The identity provider did not return the configured groups claim"))?;
        ensure!(
            claim.len() <= 256,
            "The identity provider returned too many groups"
        );
        for group in claim {
            ensure!(
                group.as_str().is_some_and(|value| !value.is_empty() &&
                    value.len() <= 256 &&
                    !value.chars().any(char::is_control)),
                "The identity provider returned an invalid groups claim"
            );
        }

        let mut desired = Vec::with_capacity(self.mappings.len());
        for mapping in &self.mappings {
            if claim.iter().any(|group| {
                group.as_str() == Some(mapping.external_group.as_str())
            }) && !desired.contains(&mapping.role_name.as_str())
            {
                desired.push(mapping.role_name.as_str());
            }
        }
        Ok(desired)
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Result;
    use serde_json::json;

    use super::*;

    #[test]
    fn omitted_claim_uses_verified_polis_upstream_groups() -> Result<()> {
        let config: FederationConfig = serde_json::from_value(json!({
            "connectionId": "trusted-provider", "enabled": true,
            "mappings": [{"externalGroup": "Finance", "roleName": "analyst"}]
        }))?;
        assert_eq!(config.claim, "raw.groups");
        assert_eq!(
            config.desired_roles(&json!({"raw": {"groups": ["Finance"]}}))?,
            vec!["analyst"]
        );
        assert!(
            config
                .desired_roles(&json!({"groups": ["Finance"]}))
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn only_explicit_mappings_from_the_selected_claim_assign_roles()
    -> Result<()> {
        let config: FederationConfig = serde_json::from_value(json!({
            "connectionId": "trusted-provider", "claim": "raw.groups", "enabled": true,
            "mappings": [{"externalGroup": "Finance", "roleName": "analyst"}, {"externalGroup": "Operations", "roleName": "operator"}]
        }))?;
        config.validate()?;
        let profile = json!({"groups":["Operations"],"raw":{"groups":["Finance", "Finance", "administrator"]}});
        assert_eq!(config.desired_roles(&profile)?, vec!["analyst"]);
        Ok(())
    }

    #[test]
    fn missing_or_malformed_claims_do_not_silently_revoke_access() -> Result<()>
    {
        let config: FederationConfig = serde_json::from_value(json!({
            "connectionId":"provider", "claim":"groups", "enabled":true,
            "mappings":[{"externalGroup":"Finance", "roleName":"analyst"}]
        }))?;
        for profile in [
            json!({}),
            json!({"groups":"Finance"}),
            json!({"groups":["Finance",12]}),
        ] {
            assert!(config.desired_roles(&profile).is_err());
        }
        assert!(config.desired_roles(&json!({"groups":[]}))?.is_empty());
        Ok(())
    }

    #[test]
    fn mappings_are_bounded_and_cannot_request_organization_administrator_roles()
    -> Result<()> {
        let valid = json!({"connectionId":"provider", "enabled":true,"mappings":[{"externalGroup":"Finance","roleName":"analyst"}]});
        for role in ["admin", "Administrator", "owner", "other/analyst", ""] {
            let mut value = valid.clone();
            *value
                .pointer_mut("/mappings/0/roleName")
                .ok_or_else(|| anyhow::anyhow!("Missing fixture role"))? =
                json!(role);
            assert!(
                serde_json::from_value::<FederationConfig>(value)?
                    .validate()
                    .is_err()
            );
        }
        let mut oversized = valid;
        *oversized.get_mut("mappings")
            .ok_or_else(|| anyhow::anyhow!("Missing fixture mappings"))? =
            json!((0..65).map(|index| json!({"externalGroup":format!("Group{index}"),"roleName":"analyst"})).collect::<Vec<_>>());
        assert!(
            serde_json::from_value::<FederationConfig>(oversized)?
                .validate()
                .is_err()
        );
        Ok(())
    }
}
