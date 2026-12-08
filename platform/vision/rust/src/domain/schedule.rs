//! Validated coordinates and opaque evidence for scheduled executions.
use chrono::{DateTime, Utc};

use crate::publication::valid_event_string;

#[derive(Clone, Copy, Debug, thiserror::Error)]
#[error("invalid scheduled execution value")]
pub(crate) struct InvalidScheduledValue;

macro_rules! textual_value {
    ($name:ident, $valid:expr) => {
        #[derive(Clone, Debug, Eq, PartialEq, Hash)]
        pub(crate) struct $name(String);

        impl $name {
            pub(crate) fn parse(
                value: String,
            ) -> Result<Self, InvalidScheduledValue> {
                if $valid(&value) {
                    Ok(Self(value))
                } else {
                    Err(InvalidScheduledValue)
                }
            }

            pub(crate) fn as_str(&self) -> &str {
                &self.0
            }
        }
    };
}

/// A validated block identifier within a published pipeline.
#[derive(
    Clone, Debug, Eq, PartialEq, Hash, serde::Serialize, serde::Deserialize,
)]
#[serde(try_from = "String")]
pub(crate) struct StepId(String);

impl TryFrom<String> for StepId {
    type Error = InvalidScheduledValue;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        if valid_event_string(&value) && !value.contains('\0') {
            Ok(Self(value))
        } else {
            Err(InvalidScheduledValue)
        }
    }
}

impl StepId {
    pub(crate) fn as_str(&self) -> &str {
        &self.0
    }
}

textual_value!(TargetId, |value: &str| value != "-" &&
    valid_event_string(value));
textual_value!(RawStorageUri, |value: &str| raw_source_key(value).is_ok());

#[derive(Clone, Copy, Eq, PartialEq)]
pub(crate) struct ScheduledInstant(DateTime<Utc>);

impl ScheduledInstant {
    pub(crate) fn parse(
        value: DateTime<Utc>,
    ) -> Result<Self, InvalidScheduledValue> {
        if value.timestamp_subsec_nanos() == 0 {
            Ok(Self(value))
        } else {
            Err(InvalidScheduledValue)
        }
    }

    pub(crate) const fn utc(self) -> DateTime<Utc> {
        self.0
    }
}

/// Validates the address while retaining the exact key sent to Gateway.
pub(crate) fn raw_source_key(
    uri: &str,
) -> Result<&str, InvalidScheduledValue> {
    if uri.is_empty() ||
        uri.len() > 4096 ||
        uri.chars().any(char::is_control) ||
        uri.contains(['?', '#'])
    {
        return Err(InvalidScheduledValue);
    }
    let parsed = url::Url::parse(uri).map_err(|_| InvalidScheduledValue)?;
    let (_, address) = uri.split_once("://").ok_or(InvalidScheduledValue)?;
    let (authority, key) =
        address.split_once('/').ok_or(InvalidScheduledValue)?;
    if parsed.scheme() != "s3" ||
        parsed.host_str().is_none() ||
        authority.is_empty() ||
        authority.contains('@') ||
        key.len() > 1020
    {
        return Err(InvalidScheduledValue);
    }
    Ok(key)
}
