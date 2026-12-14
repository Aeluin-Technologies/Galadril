//! Registry-owned tenant activation for approved executable capabilities.

use galadril_registry::domain::marketplace::InstallationValues;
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
    installation_json: Option<&'a str>,
    expected_release_sha256: Option<&'a str>,
    replacement: Option<ActivationReplacement<'a>>,
    resume_installation: bool,
}

/// The previous active release selected for an atomic version replacement.
#[derive(Clone, Copy)]
pub(crate) struct ActivationReplacement<'a> {
    pub(crate) version: &'a str,
    pub(crate) revision: Uuid,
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
            !valid_version(capability_version)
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
            installation_json: None,
            expected_release_sha256: None,
            replacement: None,
            resume_installation: false,
        })
    }

    /// Validates optional installation values, consent digest and version CAS
    /// selectors before invoking Registry's authoritative transition.
    pub(crate) fn with_installation(
        mut self,
        installation_json: Option<&'a str>,
        expected_release_sha256: Option<&'a str>,
        replaces_version: Option<&'a str>,
        replaces_revision: Option<&str>,
    ) -> Result<Self, CapabilityActivationError> {
        if self.state == CapabilityActivationState::Revoked {
            if installation_json.is_none() &&
                replaces_version.is_none() &&
                replaces_revision.is_none()
            {
                return Ok(self);
            }
            return Err(CapabilityActivationError::InvalidSelection);
        }
        if let Some(document) = installation_json {
            InstallationValues::parse(document)
                .map_err(|_| CapabilityActivationError::InvalidSelection)?;
        }
        if expected_release_sha256
            .is_some_and(|digest| !valid_release_sha256(digest))
        {
            return Err(CapabilityActivationError::InvalidSelection);
        }
        self.replacement = match (replaces_version, replaces_revision) {
            (None, None) => None,
            (Some(version), Some(revision))
                if valid_version(version) &&
                    version != self.capability_version &&
                    !self.resume_installation =>
            {
                Some(ActivationReplacement {
                    version,
                    revision: parse_activation_revision(revision)
                        .ok_or(CapabilityActivationError::InvalidSelection)?,
                })
            },
            _ => return Err(CapabilityActivationError::InvalidSelection),
        };
        self.installation_json = installation_json;
        self.expected_release_sha256 = expected_release_sha256;
        Ok(self)
    }

    /// Recovery applies only to a fenced activation of a revoked release.
    pub(crate) fn with_recovery(
        mut self,
        resume: bool,
    ) -> Result<Self, CapabilityActivationError> {
        if resume &&
            (self.state != CapabilityActivationState::Active ||
                self.expected_activation_revision.is_none() ||
                self.replacement.is_some())
        {
            return Err(CapabilityActivationError::InvalidSelection);
        }
        self.resume_installation = resume;
        Ok(self)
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

    pub(crate) const fn resume_installation(self) -> bool {
        self.resume_installation
    }

    pub(crate) const fn installation_json(self) -> Option<&'a str> {
        self.installation_json
    }

    pub(crate) const fn expected_release_sha256(self) -> Option<&'a str> {
        self.expected_release_sha256
    }

    pub(crate) const fn replacement(
        self,
    ) -> Option<ActivationReplacement<'a>> {
        self.replacement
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

fn valid_version(value: &str) -> bool {
    (1..=64).contains(&value.len()) &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() ||
                matches!(byte, b'.' | b'-' | b'+' | b'_')
        })
}

pub(crate) fn valid_release_sha256(digest: &str) -> bool {
    digest.len() == 64 &&
        digest.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn installation_rejects_malformed_values_and_partial_or_self_replacement()
    -> Result<(), CapabilityActivationError> {
        let active = CapabilityActivationRequest::new(
            "fixture.observe",
            "2.0",
            CapabilityActivationState::Active,
            None,
        )?;
        let revision = "11111111-1111-4111-8111-111111111111";
        let digest = "a".repeat(64);
        let update = active.with_installation(
            Some(r#"{"batch":2}"#),
            Some(&digest),
            Some("1.0"),
            Some(revision),
        )?;
        assert_eq!(
            update.replacement().map(|previous| previous.version),
            Some("1.0")
        );
        assert_eq!(update.expected_release_sha256(), Some(digest.as_str()));
        assert!(update.with_recovery(true).is_err());
        assert!(active.with_recovery(true).is_err());
        for request in [
            active.with_installation(
                Some(r#"{"batch":{}}"#),
                Some(&digest),
                None,
                None,
            ),
            active.with_installation(
                Some(r#"{"token":"demo"}"#),
                Some(&digest),
                None,
                None,
            ),
            active.with_installation(Some("{}"), Some("invalid"), None, None),
            active.with_installation(None, None, Some("1.0"), None),
            active.with_installation(None, None, Some("2.0"), Some(revision)),
        ] {
            assert!(matches!(
                request,
                Err(CapabilityActivationError::InvalidSelection)
            ));
        }
        let revoked = CapabilityActivationRequest::new(
            "fixture.observe",
            "2.0",
            CapabilityActivationState::Revoked,
            Some(revision),
        )?;
        assert!(revoked.with_recovery(true).is_err());
        assert!(
            revoked
                .with_installation(None, Some(&digest), None, None)?
                .expected_release_sha256()
                .is_none()
        );
        assert!(
            revoked
                .with_installation(Some("{}"), None, None, None)
                .is_err()
        );
        Ok(())
    }
}
