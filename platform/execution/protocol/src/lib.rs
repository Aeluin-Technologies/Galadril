//! Private execution RPC and purpose-separated workload credentials.
//! No worker receives an authority key, MAC, delegation, or execution claim.
#![forbid(unsafe_code)]

use std::io::Read;
use std::path::Path;

use anyhow::{Context, Result, ensure};
use prost::Message;
use ring::hmac;
use secrecy::zeroize::Zeroizing;
use sha2::{Digest, Sha256};

pub mod proto;

use proto::{Claim, Demand, RunRequest, RunResponse};

pub mod client;
pub mod configuration;
pub mod sealed;

#[cfg(test)]
mod tests;

/// Maximum encoded RPC size including frame metadata.
pub const MAX_RPC: usize = 34 * 1024 * 1024;

/// SHA-256 over the exact opaque input or authorization record.
#[must_use]
pub fn digest(bytes: &[u8]) -> [u8; 32] {
    Sha256::digest(bytes).into()
}

/// Dedicated binary key for one service or one Gateway delegation issuer.
pub struct Key(hmac::Key);

impl Key {
    /// Construct a dedicated MAC key from exactly one secret.
    fn new(secret: &[u8; 32]) -> Self {
        Self(hmac::Key::new(hmac::HMAC_SHA256, secret))
    }

    /// Read exactly 32 bytes from an operator-owned secret mount.
    ///
    /// # Errors
    /// Missing, truncated or oversized key files prevent startup.
    pub fn load(path: &Path) -> Result<Self> {
        let mut file = std::fs::File::open(path)?;
        let mut bytes = Zeroizing::new([0_u8; 32]);
        file.read_exact(bytes.as_mut())?;
        ensure!(file.read(&mut [0_u8])? == 0, "Invalid key");
        ensure!(*bytes != [0; 32], "Uninitialized key");
        Ok(Self::new(&bytes))
    }

    /// Detect accidental reuse across service identities without exporting
    /// either key or a persistent fingerprint.
    ///
    /// # Errors
    /// An indistinguishable MAC key cannot represent a separate authority.
    pub fn require_distinct(&self, other: &Self) -> Result<()> {
        const LABEL: &[u8] = b"galadril.execution.v1/key-separation";
        let tag = hmac::sign(&self.0, LABEL);
        ensure!(
            hmac::verify(&other.0, LABEL, tag.as_ref()).is_err(),
            "Duplicate execution credential"
        );
        Ok(())
    }

    /// Gateway calls this after its live authority checks have succeeded.
    #[must_use]
    pub fn delegate(&self, claim: &Claim) -> Vec<u8> {
        hmac::sign(&self.0, &frame(b"authority", claim, &[]))
            .as_ref()
            .to_vec()
    }

    /// Bind the independently authorized payload to the calling workload.
    #[must_use]
    pub fn request(
        &self,
        claim: Claim,
        delegation: Vec<u8>,
        input: Vec<u8>,
    ) -> RunRequest {
        let caller_mac =
            hmac::sign(&self.0, &frame(b"caller", &claim, &delegation))
                .as_ref()
                .to_vec();
        RunRequest {
            claim: Some(claim),
            delegation,
            caller_mac,
            input,
        }
    }

    /// Bind the granted budget and exact output to a completed operation.
    #[must_use]
    pub fn receipt(
        &self,
        claim: &Claim,
        granted: Demand,
        output: Vec<u8>,
    ) -> RunResponse {
        let receipt =
            hmac::sign(&self.0, &result_frame(claim, &granted, &output))
                .as_ref()
                .to_vec();
        RunResponse {
            operation_id: claim.operation_id.clone(),
            granted: Some(granted),
            output,
            receipt,
        }
    }

    /// Validate the authenticated response before a caller uses any bytes.
    ///
    /// # Errors
    /// Rejects substituted operation IDs, grants, receipts or outputs.
    pub fn verify_receipt(
        &self,
        claim: &Claim,
        result: &RunResponse,
    ) -> Result<()> {
        ensure!(result.operation_id == claim.operation_id, "Wrong operation");
        let grant = result.granted.as_ref().context("Missing grant")?;
        hmac::verify(
            &self.0,
            &result_frame(claim, grant, &result.output),
            &result.receipt,
        )
        .map_err(|_| anyhow::anyhow!("Invalid receipt"))?;
        let ceiling = claim.demand.as_ref().context("Missing demand")?;
        ensure!(
            grant.cpu_millis > 0 &&
                grant.cpu_millis <= ceiling.cpu_millis &&
                grant.memory_bytes > 0 &&
                grant.memory_bytes <= ceiling.memory_bytes &&
                grant.scratch_bytes <= ceiling.scratch_bytes,
            "Allocation outside delegated budget"
        );
        Ok(())
    }
}

/// Keep the purpose, length-prefixed claim and binary suffix unambiguous.
fn frame(purpose: &[u8], claim: &Claim, suffix: &[u8]) -> Vec<u8> {
    let mut bytes = b"galadril.execution.v1/".to_vec();
    bytes.extend_from_slice(purpose);
    bytes.push(0);
    bytes.extend(claim.encode_length_delimited_to_vec());
    bytes.extend_from_slice(suffix);
    bytes
}

/// Correlate the granted limits and response digest with the full claim.
fn result_frame(claim: &Claim, grant: &Demand, output: &[u8]) -> Vec<u8> {
    let mut suffix = grant.encode_length_delimited_to_vec();
    suffix.extend(digest(output));
    frame(b"receipt", claim, &suffix)
}

/// Verify two independent, purpose-bound signatures before charging capacity.
///
/// # Errors
/// A missing claim, invalid MAC, delegation or changed input denies execution.
pub fn authenticate(
    request: &RunRequest,
    authority: &Key,
    caller: &Key,
) -> Result<()> {
    authority.require_distinct(caller)?;
    let claim = request.claim.as_ref().context("Missing claim")?;
    ensure!(
        matches!(request.delegation.len(), 32 | 40) &&
            request.caller_mac.len() == 32,
        "Invalid credentials"
    );
    hmac::verify(
        &caller.0,
        &frame(b"caller", claim, &request.delegation),
        &request.caller_mac,
    )
    .map_err(|_| anyhow::anyhow!("Unauthenticated caller"))?;
    if request.delegation.len() == 40 {
        sealed::verify(authority, claim, &request.delegation)?;
    } else {
        hmac::verify(
            &authority.0,
            &frame(b"authority", claim, &[]),
            &request.delegation,
        )
        .map_err(|_| anyhow::anyhow!("Invalid delegation"))?;
    }
    ensure!(
        claim.input_sha256.as_slice() == digest(&request.input),
        "Input mismatch"
    );
    Ok(())
}
