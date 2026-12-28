//! Deterministic framing of host-owned bytes. No semantic interpretation.

use eskg_core::Key;
use sha2::{Digest, Sha256};

use crate::Refused;

pub(crate) const MAX_POSTINGS: usize = 1024;
pub(crate) const MAX_BYTES: usize = 1_048_576;

/// Exact SHA-256 commitment.
pub type Commitment = [u8; 32];

/// Bounded opaque canonical material with a checked commitment.
#[derive(Clone, PartialEq, Eq)]
pub struct Canonical(Vec<u8>);

impl Canonical {
    pub(crate) fn from_verified(bytes: &[u8]) -> Result<Self, Refused> {
        if !(1..=MAX_BYTES).contains(&bytes.len()) {
            return Err(Refused);
        }
        Ok(Self(bytes.to_vec()))
    }

    /// Admit bytes under an independently pinned digest.
    ///
    /// # Errors
    /// Refuses empty, oversized and mismatched material.
    pub fn checked(bytes: Vec<u8>, pin: Commitment) -> Result<Self, Refused> {
        if bytes.is_empty() ||
            bytes.len() > MAX_BYTES ||
            Self::digest(&bytes) != pin
        {
            return Err(Refused);
        }
        Ok(Self(bytes))
    }

    /// Compute the commitment for a byte sequence without granting trust.
    pub fn digest(bytes: &[u8]) -> Commitment {
        Sha256::digest(bytes).into()
    }

    /// Exact bytes for private verification.
    pub fn bytes(&self) -> &[u8] {
        &self.0
    }
}

/// Host-authenticated retry namespace. All identifiers are mandatory.
#[derive(Clone)]
pub struct Scope {
    /// Authenticated tenant.
    pub tenant: Key,
    /// Dependency-closed authorized publication universe.
    pub domain: Key,
    /// Acting principal.
    pub principal: Key,
    /// Verified workload.
    pub workload: Key,
    /// Delegated grant instance.
    pub grant: Key,
    /// Business owner.
    pub owner: Key,
    /// Approved installation.
    pub installation: Key,
    /// Origin workspace.
    pub workspace: Key,
    /// Authorized collection.
    pub collection: Key,
    /// Approved purpose.
    pub purpose: Key,
    /// Intended audience.
    pub destination: Key,
    /// Operation contract.
    pub operation: Key,
}

/// Immutable activation position and chained digest.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Head {
    /// Domain-local position.
    pub position: i64,
    /// Commitment to the previous chain and this activation.
    pub digest: Commitment,
}
impl Head {
    /// Only valid position zero.
    pub const GENESIS: Self = Self {
        position: 0,
        digest: [0; 32],
    };
}

/// Complete operation accepted by the host.
#[derive(Clone)]
pub struct Command {
    /// Authenticated identity and routing.
    pub scope: Scope,
    /// Retry identity within scope.
    pub request: Key,
    /// Non-reusable operation identity across grants in this domain.
    pub business: Key,
    /// Required predecessor.
    pub expected: Head,
    /// Durable generation serialized with revocation.
    pub fence: i64,
    /// Active authority binding.
    pub authority: Commitment,
    /// Exact definition closure.
    pub definition: Commitment,
    /// Authenticated input cut manifest.
    pub cut: Commitment,
    /// Canonical immutable request body.
    pub payload: Canonical,
}

/// Ordered reverse posting. Sequence position distinguishes repeated uses.
#[derive(Clone, PartialEq, Eq)]
pub struct Posting {
    /// Authenticated scoped contributor pin.
    pub input: Commitment,
    /// Consumer and site commitment.
    pub consumer: Commitment,
}

/// Complete verified private result for one recorded input.
#[derive(Clone, PartialEq, Eq)]
pub struct Candidate {
    /// Signed UTC microseconds of production, supplied by a trusted producer.
    pub produced_at: i64,
    /// Exact private outcome.
    pub output: Canonical,
    /// Complete obligation and evidence manifest.
    pub proof: Canonical,
    /// Canonical, ordered reverse dependencies.
    pub postings: Vec<Posting>,
    /// Private intent. Delivery requires another live permit.
    pub delivery: Canonical,
}

/// Activated result bound to immutable service clocks.
#[derive(Clone, PartialEq, Eq)]
pub struct Receipt {
    /// Domain frontier after activation.
    pub head: Head,
    /// Input recording in UTC microseconds.
    pub recorded_at: i64,
    /// Recording of the proof and result in UTC microseconds.
    pub proof_recorded_at: i64,
    /// Entire batch availability in UTC microseconds.
    pub known_at: i64,
    /// Verified private material.
    pub result: Candidate,
}

/// Durable operation state. Recording is never operational publication.
#[derive(Clone, PartialEq, Eq)]
pub enum State {
    /// Pending verified work, with its input recording instant.
    Recorded(i64),
    /// Committed outcome and delivery intent.
    Active(Receipt),
}

impl State {
    /// Immutable input recording time for the approved producer.
    pub fn recorded_at(&self) -> i64 {
        match self {
            Self::Recorded(at) => *at,
            Self::Active(receipt) => receipt.recorded_at,
        }
    }
}

fn append(bytes: &mut Vec<u8>, value: &[u8]) -> Result<(), Refused> {
    let len = u32::try_from(value.len()).map_err(|_| Refused)?;
    bytes.extend_from_slice(&len.to_be_bytes());
    bytes.extend_from_slice(value);
    Ok(())
}

pub(crate) fn recording(request: Commitment, at: i64) -> Commitment {
    let mut hash = Sha256::new();
    hash.update(b"eskg.recording.v1");
    hash.update(request);
    hash.update(at.to_be_bytes());
    hash.finalize().into()
}

fn key_bytes<'a>(rest: &mut &'a [u8]) -> Result<&'a [u8], Refused> {
    let (size, bytes) = rest.split_first_chunk::<4>().ok_or(Refused)?;
    let count =
        usize::try_from(u32::from_be_bytes(*size)).map_err(|_| Refused)?;
    if !(1..=256).contains(&count) {
        return Err(Refused);
    }
    let (key, tail) = bytes.split_at_checked(count).ok_or(Refused)?;
    *rest = tail;
    Ok(key)
}

impl Scope {
    pub(crate) fn verify_indexes(
        &self,
        envelope: &[u8],
        actor: Commitment,
        request: &str,
        business: &str,
    ) -> Result<(), Refused> {
        let mut rest =
            envelope.strip_prefix(b"eskg.scope.v1").ok_or(Refused)?;
        if key_bytes(&mut rest)? != self.tenant.as_str().as_bytes() ||
            key_bytes(&mut rest)? != self.domain.as_str().as_bytes()
        {
            return Err(Refused);
        }
        // The remaining ten owner-bound scope fields belong to the prior
        // actor.
        for _ in 0..10 {
            key_bytes(&mut rest)?;
        }
        let size = envelope.len().checked_sub(rest.len()).ok_or(Refused)?;
        if Canonical::digest(envelope.get(..size).ok_or(Refused)?) != actor ||
            key_bytes(&mut rest)? != request.as_bytes() ||
            key_bytes(&mut rest)? != business.as_bytes()
        {
            return Err(Refused);
        }
        Ok(())
    }
}

impl Command {
    pub(crate) fn validate(&self) -> Result<(), Refused> {
        if self.fence < 1 ||
            self.expected.position < 0 ||
            self.expected.position == i64::MAX ||
            ((self.expected.position == 0) !=
                (self.expected.digest == [0; 32]))
        {
            return Err(Refused);
        }
        Ok(())
    }

    pub(crate) fn identity(&self) -> Result<Vec<u8>, Refused> {
        let s = &self.scope;
        let mut bytes = b"eskg.scope.v1".to_vec();
        for field in [
            &s.tenant,
            &s.domain,
            &s.principal,
            &s.workload,
            &s.grant,
            &s.owner,
            &s.installation,
            &s.workspace,
            &s.collection,
            &s.purpose,
            &s.destination,
            &s.operation,
        ] {
            append(&mut bytes, field.as_str().as_bytes())?;
        }
        Ok(bytes)
    }

    pub(crate) fn envelope(&self) -> Result<Vec<u8>, Refused> {
        let mut bytes = self.identity()?;
        append(&mut bytes, self.request.as_str().as_bytes())?;
        append(&mut bytes, self.business.as_str().as_bytes())?;
        bytes.extend(self.expected.position.to_be_bytes());
        bytes.extend(self.expected.digest);
        bytes.extend(self.fence.to_be_bytes());
        bytes.extend(self.authority);
        bytes.extend(self.definition);
        bytes.extend(self.cut);
        append(&mut bytes, self.payload.bytes())?;
        Ok(bytes)
    }
}

impl Candidate {
    /// Validate the complete reverse index before recording a pending input.
    ///
    /// # Errors
    /// Refuses a result whose postings cannot all be stored.
    pub fn validate(&self) -> Result<(), Refused> {
        if self.postings.len() > MAX_POSTINGS {
            return Err(Refused);
        }
        Ok(())
    }
}

impl Receipt {
    pub(crate) fn commitment(&self, request: Commitment) -> Commitment {
        let mut hash = Sha256::new();
        hash.update(b"eskg.activation.v1");
        hash.update(request);
        hash.update(self.head.position.to_be_bytes());
        for instant in [
            self.recorded_at,
            self.result.produced_at,
            self.proof_recorded_at,
            self.known_at,
        ] {
            hash.update(instant.to_be_bytes());
        }
        for blob in [
            &self.result.output,
            &self.result.proof,
            &self.result.delivery,
        ] {
            hash.update(Canonical::digest(blob.bytes()));
        }
        for posting in &self.result.postings {
            hash.update(posting.input);
            hash.update(posting.consumer);
        }
        hash.finalize().into()
    }
}
