//! Request facts consumed by the authorization boundary.

/// Verified request context shared by policy checks and audit recording.
#[derive(
    Debug, Default, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize,
)]
pub struct QueryContext {
    /// Set only after the authenticated transport rechecks revocable MFA.
    pub mfa_verified: bool,
    pub entity_id: Option<String>,
    pub modality: Option<String>,
    pub state_type: Option<String>,
    pub gis_zone: Option<String>,
    pub role: Option<String>,
    pub region: Option<String>,
    pub internal_device: bool,
    pub hour_utc: i64,
    pub request_id: String,
    pub trace_id: Option<String>,
}
