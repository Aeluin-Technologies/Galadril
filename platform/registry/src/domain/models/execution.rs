//! Receipts contain no connection material. Reopening a receipt is a lookup
//! against an immutable snapshot, never a grant to invoke a provider.

use serde::{Deserialize, Serialize};

use super::contract::Capability;

/// Owner and precedence of the selected binding.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Origin {
    /// Platform-funded default.
    Platform,
    /// Tenant-funded capability default.
    TenantDefault,
    /// Tenant-funded override for the exact logical slot.
    TenantBinding,
}

/// A single immutable resolution. The revision is scoped to the owner.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ModelExecution {
    /// Authenticated tenant.
    pub tenant: String,
    /// Requested logical operation.
    pub slot: String,
    /// Requested model capability.
    pub capability: Capability,
    /// Selected funding and ownership scope.
    pub origin: Origin,
    /// Immutable owner snapshot.
    pub profile_revision: String,
    /// Admission UUID shared by both encoder roles.
    pub execution_id: String,
    /// Profile-local deployment.
    pub deployment: String,
    /// Effective model identifier.
    pub model: String,
    /// Declared model revision.
    pub revision: String,
    /// Serving provider.
    pub provider: String,
    /// Protocol or native runtime identifier.
    pub adapter: String,
    /// Binding and execution contract fingerprint.
    pub contract_sha256: String,
    /// Remote weights cannot be independently attested.
    pub remote_weights_unverified: bool,
}

impl ModelExecution {
    /// Logical identity of the selected model.
    pub fn model(&self) -> &str {
        &self.model
    }

    /// Billing owner and effective configuration source.
    pub fn origin(&self) -> Origin {
        self.origin
    }
}
