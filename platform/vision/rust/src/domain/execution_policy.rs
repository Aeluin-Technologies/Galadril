//! Lease duration and retry policy independent of storage and transport.

use std::time::Duration;

/// The execution lease lifetime is outside the supported whole-second range.
#[derive(Clone, Copy, Debug, Eq, PartialEq, thiserror::Error)]
#[error("invalid execution lease duration")]
pub struct InvalidLeaseDuration;

/// Positive whole-second lifetime of an execution lease.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct LeaseDuration(i32);

impl LeaseDuration {
    /// Creates a lease duration expressed in whole seconds.
    ///
    /// # Errors
    ///
    /// Rejects zero, subsecond precision and lengths beyond the signed 32-bit
    /// range.
    pub fn new(duration: Duration) -> Result<Self, InvalidLeaseDuration> {
        let seconds = i32::try_from(duration.as_secs())
            .map_err(|_| InvalidLeaseDuration)?;
        if seconds == 0 || duration.subsec_nanos() != 0 {
            return Err(InvalidLeaseDuration);
        }

        Ok(Self(seconds))
    }

    pub(crate) const fn seconds(self) -> i32 {
        self.0
    }
}

/// Policy decision for publication after a failed execution attempt.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum FailureDisposition {
    /// Publish exactly the next attempt under the same logical command ID.
    Retry,
    /// Publish the terminal failure and stop dispatching the command.
    Terminal,
}

impl FailureDisposition {
    /// Applies the bounded attempt policy to an eligible failure.
    #[must_use]
    pub const fn for_attempt(
        retryable: bool,
        attempt: u32,
        limit: u32,
    ) -> Self {
        if retryable && attempt < limit {
            Self::Retry
        } else {
            Self::Terminal
        }
    }
}

/// Stable identity of an execution command, independent of its retry attempt.
#[derive(
    Clone,
    Copy,
    Debug,
    Eq,
    Hash,
    PartialEq,
    serde::Serialize,
    serde::Deserialize,
)]
#[serde(transparent)]
pub struct ExecutionCommandId(uuid::Uuid);

impl From<uuid::Uuid> for ExecutionCommandId {
    fn from(value: uuid::Uuid) -> Self {
        Self(value)
    }
}

impl ExecutionCommandId {
    /// Returns the broker representation at a serialization boundary.
    #[must_use]
    pub const fn as_uuid(self) -> uuid::Uuid {
        self.0
    }
}

/// Stable publication key, independent of causal correlation.
#[derive(Clone, Copy, Eq, PartialEq)]
pub struct EventKey(uuid::Uuid);

impl From<uuid::Uuid> for EventKey {
    fn from(value: uuid::Uuid) -> Self {
        Self(value)
    }
}

impl EventKey {
    /// Returns the UUID at the protocol boundary.
    #[must_use]
    pub const fn as_uuid(self) -> uuid::Uuid {
        self.0
    }
}

/// Causal correlation carried across commands and events.
#[derive(Clone, Copy, Eq, PartialEq)]
pub struct CorrelationId(uuid::Uuid);

impl From<uuid::Uuid> for CorrelationId {
    fn from(value: uuid::Uuid) -> Self {
        Self(value)
    }
}

impl CorrelationId {
    /// Returns the UUID at the protocol boundary.
    #[must_use]
    pub const fn as_uuid(self) -> uuid::Uuid {
        self.0
    }
}

/// Write fence for a single execution lease.
#[derive(Clone, Copy, Eq, PartialEq)]
pub struct LeaseToken(uuid::Uuid);

impl From<uuid::Uuid> for LeaseToken {
    fn from(value: uuid::Uuid) -> Self {
        Self(value)
    }
}

impl LeaseToken {
    /// Returns the UUID at the protocol boundary.
    #[must_use]
    pub const fn as_uuid(self) -> uuid::Uuid {
        self.0
    }
}
