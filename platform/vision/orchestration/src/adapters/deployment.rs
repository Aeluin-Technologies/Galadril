//! A director signs device-specific authorization independently of TUF
//! targets. Sign the exact typed bytes with domain separation before parsing
//! any JSON.

use std::fmt;

use ring::digest::{SHA256, digest};
use ring::rand::SystemRandom;
use ring::signature::{ED25519, Ed25519KeyPair, KeyPair, UnparsedPublicKey};
use serde::Serialize;
use serde::de::DeserializeOwned;

pub use crate::domain::deployment::*;

const ASSIGN: &[u8] = b"galadril.assignment.v1\0";
const ATTEST: &[u8] = b"galadril.inventory.v1\0";
const REPORT: &[u8] = b"galadril.observation.v1\0";
const RECEIPT: &[u8] = b"galadril.receipt.v1\0";
const RAW: &[u8] = b"galadril.raw-export.v1\0";
/// Includes the signature and domain prefix. Does not include model bytes.
pub const MAX_ENVELOPE: usize = 8192;

impl Target {
    /// Pins immutable bytes before the operator approves publication.
    ///
    /// # Errors
    /// Empty or unrepresentable payloads have no address.
    pub fn new(content: &[u8]) -> Result<Self, Error> {
        let bytes = u64::try_from(content.len())
            .ok()
            .and_then(std::num::NonZeroU64::new)
            .ok_or(Error::Invalid)?;
        Ok(Self {
            sha256: digest(&SHA256, content)
                .as_ref()
                .try_into()
                .map_err(|_| Error::Invalid)?,
            bytes,
        })
    }
}

impl fmt::Display for Target {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        for byte in self.sha256 {
            write!(out, "{byte:02x}")?;
        }
        Ok(())
    }
}

/// Individually provisioned Ed25519 signer, never serialized or logged.
pub struct Identity(Ed25519KeyPair, PublicKey);

impl Identity {
    /// Creates an ephemeral identity for isolated qualification.
    ///
    /// # Errors
    /// Fails if system entropy or key initialization fails.
    pub fn generate() -> Result<Self, Error> {
        let key = Ed25519KeyPair::generate_pkcs8(&SystemRandom::new())
            .map_err(|_| Error::Identity)?;
        Self::from_pkcs8(key.as_ref())
    }

    /// Imports operator-provisioned PKCS#8 v2 bytes without retaining the
    /// slice.
    ///
    /// # Errors
    /// Rejects inconsistent and malformed keys.
    pub fn from_pkcs8(bytes: &[u8]) -> Result<Self, Error> {
        let pair =
            Ed25519KeyPair::from_pkcs8(bytes).map_err(|_| Error::Identity)?;
        let public = PublicKey(
            pair.public_key()
                .as_ref()
                .try_into()
                .map_err(|_| Error::Identity)?,
        );
        Ok(Self(pair, public))
    }

    /// Returns only the public verification key.
    pub fn public(&self) -> PublicKey {
        self.1
    }

    fn sign(
        &self,
        domain: &[u8],
        message: &impl Serialize,
    ) -> Result<Vec<u8>, Error> {
        let mut bytes = Vec::with_capacity(1024);
        bytes.extend_from_slice(domain);
        serde_json::to_writer(&mut bytes, message)
            .map_err(|_| Error::Invalid)?;
        let signature = self.0.sign(&bytes);
        bytes.extend_from_slice(signature.as_ref());
        if bytes.len() > MAX_ENVELOPE {
            return Err(Error::Invalid);
        }
        Ok(bytes)
    }

    /// Responds to a fresh challenge with this device's inventory.
    ///
    /// # Errors
    /// Rejects another device's inventory or oversized data.
    pub fn attest(&self, inventory: &Inventory) -> Result<Vec<u8>, Error> {
        if inventory.device.key != self.public() {
            return Err(Error::Denied);
        }
        self.sign(ATTEST, inventory)
    }

    /// Signs an operator-approved grant after checking the enrolled device.
    /// The caller owns challenge consumption and publication sequence
    /// allocation.
    ///
    /// # Errors
    /// Rejects missing proof, stale challenges and incompatible workloads.
    #[tracing::instrument(name = "deployment.publish", skip_all, err)]
    pub fn publish(
        &self,
        grant: &Grant,
        proof: &[u8],
        challenge: [u8; 32],
        now: u64,
    ) -> Result<Vec<u8>, Error> {
        let inventory: Inventory = grant.device.key.verify(ATTEST, proof)?;
        if challenge == [0; 32] ||
            inventory.challenge != challenge ||
            self.public() == grant.device.key
        {
            return Err(Error::Denied);
        }
        grant.admit(&inventory, now)?;
        self.sign(ASSIGN, grant)
    }

    /// Signs one observation for deferred transmission.
    ///
    /// # Errors
    /// Rejects invalid encodings.
    pub fn report(&self, record: &Record) -> Result<Vec<u8>, Error> {
        record.validate()?;
        self.sign(REPORT, record)
    }

    /// Issues a receipt only after the authorized intake commits the report.
    /// The host must recheck current export rights in the same transaction
    /// and deduplicate by the supplied immutable id, including after ack loss.
    ///
    /// # Errors
    /// Denies forged, expired, cross-device or uncommitted observations.
    #[tracing::instrument(name = "deployment.receive", skip_all, err)]
    pub fn receive(
        &self,
        enrolled: &Device,
        assignment: &[u8],
        signed: &[u8],
        now: u64,
        commit: impl FnOnce(Target, &Record) -> Result<(), Error>,
    ) -> Result<Vec<u8>, Error> {
        let (_, record) =
            self.check_report(enrolled, assignment, signed, now)?;
        let id = Target::new(signed)?;
        commit(id, &record)?;
        self.sign(RECEIPT, &id)
    }

    fn check_report(
        &self,
        enrolled: &Device,
        assignment: &[u8],
        signed: &[u8],
        now: u64,
    ) -> Result<(Grant, Record), Error> {
        let grant = self.public().assignment(assignment)?;
        let record = enrolled.key.observation(signed)?;
        if &grant.device != enrolled ||
            record.assignment != Target::new(assignment)? ||
            !(grant.valid_from..grant.execute_until)
                .contains(&record.captured) ||
            !(record.captured..grant.export_until).contains(&now)
        {
            return Err(Error::Denied);
        }
        Ok((grant, record))
    }

    /// Signs an explicit operator decision after checking the original
    /// accepted report. The host must verify current export policy first.
    ///
    /// # Errors
    /// Rejects unbound data, expired authority and invalid identities.
    #[tracing::instrument(name = "deployment.authorize_raw", skip_all, err)]
    pub fn authorize_raw(
        &self,
        enrolled: &Device,
        assignment: &[u8],
        signed: &[u8],
        permit: &RawPermit,
        now: u64,
    ) -> Result<Vec<u8>, Error> {
        let (grant, record) =
            self.check_report(enrolled, assignment, signed, now)?;
        if permit.report != Target::new(signed)? ||
            permit.assignment != record.assignment ||
            permit.valid_from < record.captured ||
            !(permit.valid_from..permit.expires).contains(&now) ||
            permit.expires > grant.export_until
        {
            return Err(Error::Denied);
        }
        self.sign(RAW, permit)
    }
}

impl PublicKey {
    /// Verify a raw transfer decision before matching it to retained data.
    ///
    /// # Errors
    /// Rejects stale permits, unrelated signatures and malformed metadata.
    pub fn raw_permit(
        &self,
        bytes: &[u8],
        now: u64,
    ) -> Result<RawPermit, Error> {
        let permit: RawPermit = self.verify(RAW, bytes)?;
        if !(permit.valid_from..permit.expires).contains(&now) {
            return Err(Error::Denied);
        }
        Ok(permit)
    }

    fn verify<T: DeserializeOwned>(
        &self,
        domain: &[u8],
        signed: &[u8],
    ) -> Result<T, Error> {
        if signed.len() > MAX_ENVELOPE {
            return Err(Error::Invalid);
        }
        let (body, signature) =
            signed.split_last_chunk::<64>().ok_or(Error::Invalid)?;
        UnparsedPublicKey::new(&ED25519, self.0)
            .verify(body, signature)
            .map_err(|_| Error::Identity)?;
        serde_json::from_slice(
            body.strip_prefix(domain).ok_or(Error::Invalid)?,
        )
        .map_err(|_| Error::Invalid)
    }

    /// Authenticates a grant before local device, time and history checks.
    ///
    /// # Errors
    /// Rejects malformed or unauthenticated assignments.
    pub fn assignment(&self, signed: &[u8]) -> Result<Grant, Error> {
        self.verify(ASSIGN, signed)
    }

    /// Verifies the original capture bytes before retransmission or intake.
    ///
    /// # Errors
    /// Rejects corrupt reports and unset trace or span identifiers.
    pub fn observation(&self, signed: &[u8]) -> Result<Record, Error> {
        let record: Record = self.verify(REPORT, signed)?;
        record.validate()?;
        Ok(record)
    }

    /// Verifies the exact report before allowing outbox removal.
    ///
    /// # Errors
    /// Rejects foreign or forged acknowledgments.
    pub fn confirm(&self, signed: &[u8], receipt: &[u8]) -> Result<(), Error> {
        let target: Target = self.verify(RECEIPT, receipt)?;
        if target != Target::new(signed)? {
            return Err(Error::Denied);
        }
        Ok(())
    }
}
