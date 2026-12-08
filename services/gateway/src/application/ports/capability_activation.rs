//! Registry-owned tenant activation for approved executable capabilities.

use uuid::Uuid;

/// The administrator's requested transition for one immutable release.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum CapabilityActivationState {
    /// Allow new use of the approved release.
    Active,
    /// Deny new use while retaining historical provenance.
    Revoked,
}

/// An exact release selector and its compare-and-set precondition.
#[derive(Clone, Copy)]
pub struct CapabilityActivationRequest<'a> {
    capability_id: &'a str,
    capability_version: &'a str,
    state: CapabilityActivationState,
    expected_activation_revision: Option<Uuid>,
}

impl<'a> CapabilityActivationRequest<'a> {
    /// Validates public request values without resolving or granting
    /// privileges.
    ///
    /// An absent activation revision selects a release with no prior
    /// transition. Registry independently verifies the approved release and
    /// applies the compare-and-set operation.
    ///
    /// # Errors
    /// Rejects malformed release identifiers, versions and noncanonical UUIDv4
    /// preconditions.
    pub fn new(
        capability_id: &'a str,
        capability_version: &'a str,
        state: CapabilityActivationState,
        expected_activation_revision: Option<&str>,
    ) -> Result<Self, CapabilityActivationError> {
        if capability_id.len() > 128 ||
            !capability_id.contains('.') ||
            !capability_id.split('.').all(|segment| {
                segment
                    .as_bytes()
                    .first()
                    .is_some_and(u8::is_ascii_lowercase) &&
                    segment.bytes().all(|byte| {
                        byte.is_ascii_lowercase() ||
                            byte.is_ascii_digit() ||
                            matches!(byte, b'-' | b'_')
                    })
            }) ||
            capability_version.is_empty() ||
            capability_version.len() > 64 ||
            !capability_version.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() ||
                    matches!(byte, b'.' | b'-' | b'+' | b'_')
            })
        {
            return Err(CapabilityActivationError::InvalidSelection);
        }

        let expected_activation_revision = expected_activation_revision
            .map(|value| {
                parse_activation_revision(value)
                    .ok_or(CapabilityActivationError::InvalidSelection)
            })
            .transpose()?;
        Ok(Self {
            capability_id,
            capability_version,
            state,
            expected_activation_revision,
        })
    }

    /// Returns the exact released capability identifier.
    pub const fn capability_id(self) -> &'a str {
        self.capability_id
    }

    /// Returns the exact capability version.
    pub const fn capability_version(self) -> &'a str {
        self.capability_version
    }

    /// Returns the desired activation disposition.
    pub const fn state(self) -> CapabilityActivationState {
        self.state
    }

    /// Returns the expected prior activation revision, if any.
    pub const fn expected_activation_revision(self) -> Option<Uuid> {
        self.expected_activation_revision
    }
}

/// A Registry-confirmed activation transition.
pub struct CapabilityActivationReceipt {
    /// Committed revision to present in the next transition.
    pub activation_revision: Uuid,
}

/// Public transition failures safe to disclose after authorization.
#[derive(Debug, Eq, PartialEq)]
pub enum CapabilityActivationError {
    /// The selection is malformed, unknown or unapproved.
    InvalidSelection,
    /// The supplied precondition no longer matches Registry state.
    Conflict,
    /// Registry did not confirm the requested transition.
    Unavailable,
}

impl std::fmt::Display for CapabilityActivationError {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str(match self {
            Self::InvalidSelection => {
                "Invalid executable capability activation selection"
            },
            Self::Conflict => "Executable capability activation changed",
            Self::Unavailable => {
                "Executable capability activation unavailable"
            },
        })
    }
}

impl std::error::Error for CapabilityActivationError {}

/// Persists an activation under Registry's release and concurrency policy.
#[async_trait::async_trait]
pub trait CapabilityActivation: Send + Sync {
    /// Applies a transition after Gateway authorizes a verified tenant user.
    ///
    /// # Errors
    /// Returns an error when the release is unavailable, the precondition
    /// differs, or Registry cannot confirm the exact transition.
    async fn set_activation(
        &self,
        tenant_id: &str,
        actor_id: &str,
        request: CapabilityActivationRequest<'_>,
    ) -> Result<CapabilityActivationReceipt, CapabilityActivationError>;
}

/// Parses the canonical UUIDv4 representation used on the activation wire.
pub(crate) fn parse_activation_revision(value: &str) -> Option<Uuid> {
    Uuid::parse_str(value).ok().filter(|revision| {
        revision.get_version_num() == 4 &&
            revision.hyphenated().to_string() == value
    })
}
