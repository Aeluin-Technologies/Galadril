//! Authentication of the Intake-to-Vision source delivery.
use std::io::{self, Read};

use ring::hmac;
use secrecy::zeroize::Zeroizing;
use subtle::ConstantTimeEq;

/// Exactly one binary authentication header is required on a raw source
/// record.
pub const HEADER: &str = "galadril-ingestion-mac";

/// Authenticated Kafka coordinates and exact serialized payload.
#[derive(Clone, Copy)]
pub struct Frame<'a> {
    /// Source topic, never a downstream worker queue.
    pub topic: &'a str,
    /// Observation identity used for partitioning.
    pub key: &'a [u8],
    /// Tenant in the publication headers.
    pub tenant: &'a str,
    /// Pipeline in the publication headers.
    pub pipeline: &'a str,
    /// Immutable revision in the publication headers.
    pub revision: &'a str,
    /// Entire wire representation, including Confluent framing.
    pub payload: &'a [u8],
}

/// Service-only delivery key, independent of Gateway effect credentials.
pub struct DeliveryKey(hmac::Key);

impl DeliveryKey {
    /// Read exactly 32 bytes from the operator-provisioned mount at startup.
    ///
    /// # Errors
    ///
    /// Missing, truncated or oversized secrets prevent startup.
    pub fn load() -> io::Result<Self> {
        let mut input =
            std::fs::File::open("/run/ingestion-delivery/kafka-key")?;
        let mut raw = Zeroizing::new([0_u8; 32]);
        input.read_exact(raw.as_mut())?;
        if input.read(&mut [0_u8])? != 0 {
            return Err(io::Error::from(io::ErrorKind::InvalidData));
        }
        Ok(Self::from_bytes(&raw))
    }

    /// Initialize from exactly one secret, without retaining its raw bytes.
    #[must_use]
    pub fn from_bytes(bytes: &[u8; 32]) -> Self {
        Self(hmac::Key::new(hmac::HMAC_SHA256, bytes))
    }

    /// Authenticate a length-framed message without copying the payload.
    #[must_use]
    pub fn sign(&self, frame: Frame<'_>) -> hmac::Tag {
        let mut context = hmac::Context::with_key(&self.0);
        context.update(b"galadril.ingestion.v1");
        for field in [
            frame.topic.as_bytes(),
            frame.key,
            frame.tenant.as_bytes(),
            frame.pipeline.as_bytes(),
            frame.revision.as_bytes(),
            frame.payload,
        ] {
            context.update(&(field.len() as u64).to_be_bytes());
            context.update(field);
        }
        context.sign()
    }

    /// Verify a single non-null MAC in constant time for equal-length tags.
    pub fn accepts<'a>(
        &self,
        frame: Frame<'_>,
        headers: impl IntoIterator<Item = Option<&'a [u8]>>,
    ) -> bool {
        let mut headers = headers.into_iter();
        let (Some(Some(tag)), None) = (headers.next(), headers.next()) else {
            return false;
        };
        bool::from(self.sign(frame).as_ref().ct_eq(tag))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_tampered_bytes_routes_and_ambiguous_headers() {
        let key = DeliveryKey::from_bytes(&[7; 32]);
        let frame = Frame {
            topic: "raw",
            key: b"key",
            tenant: "one",
            pipeline: "a",
            revision: "b",
            payload: b"datum",
        };
        let tag = key.sign(frame);
        let supplied = Some(tag.as_ref());
        assert!(key.accepts(frame, [supplied]));
        assert!(!key.accepts(frame, [supplied, supplied]));
        assert!(!key.accepts(frame, [None, supplied]));
        assert!(!key.accepts(frame, []));
        for other in [
            Frame {
                topic: "other",
                ..frame
            },
            Frame {
                key: b"Key",
                ..frame
            },
            Frame {
                tenant: "on",
                pipeline: "ea",
                ..frame
            },
            Frame {
                revision: "next",
                ..frame
            },
            Frame {
                payload: b"Datum",
                ..frame
            },
        ] {
            assert!(!key.accepts(other, [supplied]));
        }
    }
}
