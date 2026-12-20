//! Bounded decoding for operator records, credentials and recovery snapshots.

use std::io::Read;

use anyhow::{Result, ensure};
use serde::de::DeserializeOwned;

/// The trusted consumer selects the maximum wire size and root shape.
#[derive(Clone, Copy)]
pub enum Record {
    /// One deployment or credential object.
    Credential,
    /// A complete deployment or recovery image, including denial arrays.
    Snapshot,
}

impl Record {
    /// Decode exactly one bounded UTF-8 record using the target schema.
    /// Keep the serde recursion guard and reject trailing input.
    ///
    /// # Errors
    /// Malformed, incomplete, oversized or concatenated records fail closed.
    pub fn decode<T: DeserializeOwned>(self, input: impl Read) -> Result<T> {
        let limit: usize = match self {
            Self::Credential => 4096,
            Self::Snapshot => 1024 * 1024,
        };
        let mut bytes = Vec::new();
        input
            .take(u64::try_from(limit)? + 1)
            .read_to_end(&mut bytes)?;
        ensure!(bytes.len() <= limit, "Oversized execution record");
        let text = std::str::from_utf8(&bytes)?;
        let trimmed = text.trim_ascii();
        let object = trimmed.starts_with('{') && trimmed.ends_with('}');
        let list = matches!(self, Self::Snapshot) &&
            trimmed.starts_with('[') &&
            trimmed.ends_with(']');
        ensure!(object || list, "Invalid execution record");
        let mut decoder = serde_json::Deserializer::from_str(text);
        let value = T::deserialize(&mut decoder)?;
        decoder.end()?;
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use serde::Deserialize;

    use super::{Record, Result};

    #[derive(Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Identity {
        id: u64,
    }

    /// Reject ambiguous grants even if the first record is valid.
    #[test]
    fn credentials_must_be_single_bounded_objects() -> Result<()> {
        let valid = br#"{"id":7}"#;
        for data in [
            b"[]".as_slice(),
            br#"{"id":7}{}"#,
            br#"{"id":7,"id":8}"#,
            br#"{"id":7,"extra":1}"#,
            b"{\xff}",
        ] {
            assert!(Record::Credential.decode::<Identity>(data).is_err());
        }
        let mut padded = valid.to_vec();
        padded.resize(4096, b' ');
        assert_eq!(
            Record::Credential.decode::<Identity>(padded.as_slice())?.id,
            7
        );
        padded.push(b' ');
        assert!(
            Record::Credential
                .decode::<Identity>(padded.as_slice())
                .is_err()
        );
        assert!(
            Record::Snapshot
                .decode::<Vec<u64>>(b"[]".as_slice())?
                .is_empty()
        );
        Ok(())
    }
}
