//! Scoped deployment credentials for hosts that already enforce live
//! decisions. The offline issuer binds the tenant, publication, service,
//! artifact and limits. A separate caller key authenticates each fresh input
//! and operation.
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

use anyhow::{Context, Result, ensure};
use prost::Message;
use ring::hmac;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::client::Delegation;
use crate::proto::{Claim, Demand};
use crate::{Key, digest, frame};

/// Operator input for a bounded, revocable deployment of one sealed program.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    service: String,
    tenant: String,
    artifact: [u8; 32],
    authorization: [u8; 32],
    cpu_millis: u64,
    memory_bytes: u64,
    expires_at_ms: u64,
}

/// A signed deployment can authorize several unique calls, until revoked or
/// expired. It never contains an issuer or caller key.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Permit {
    scope: Scope,
    signature: [u8; 32],
}

/// Return trusted wall time in the same units as live grants.
fn now() -> Result<u64> {
    Ok(SystemTime::now()
        .duration_since(UNIX_EPOCH)?
        .as_millis()
        .try_into()?)
}

impl Scope {
    /// Build the fixed part of the authority. Dynamic fields are set only by
    /// the authenticated caller after admission of an individual operation.
    fn template(&self) -> Claim {
        Claim {
            service: self.service.clone(),
            tenant: self.tenant.clone(),
            profile: "sealed.v1".into(),
            artifact_sha256: self.artifact.to_vec(),
            authorization_sha256: self.authorization.to_vec(),
            expires_at_ms: self.expires_at_ms,
            demand: Some(Demand {
                cpu_millis: self.cpu_millis,
                memory_bytes: self.memory_bytes,
                scratch_bytes: 0,
            }),
            ..Claim::default()
        }
    }

    /// Apply identical scope checks on issuance and on deployment.
    fn validate(&self) -> Result<()> {
        let remaining = self
            .expires_at_ms
            .checked_sub(now()?)
            .context("Expired approval")?;
        ensure!(
            (1..=86400000).contains(&remaining) &&
                (1..=128).contains(&self.service.len()) &&
                (1..=128).contains(&self.tenant.len()) &&
                self.artifact != [0; 32] &&
                self.authorization != [0; 32] &&
                self.cpu_millis > 0 &&
                self.memory_bytes > 0,
            "Invalid sealed scope"
        );
        Ok(())
    }

    /// Issue only from the isolated provisioning job after operator approval.
    ///
    /// # Errors
    /// Empty identities, invalid pins and validity over one day are rejected.
    pub fn approve(self, authority: &Key) -> Result<Permit> {
        self.validate()?;
        let tag = hmac::sign(
            &authority.0,
            &frame(b"sealed-deployment", &self.template(), &[]),
        );
        Ok(Permit {
            scope: self,
            signature: tag.as_ref().try_into()?,
        })
    }
}

impl Permit {
    /// Load a bounded deployment certificate without accessing any key.
    ///
    /// # Errors
    /// Invalid or oversized deployment files fail admission.
    pub fn load(path: &Path) -> Result<Self> {
        let value: Self = crate::configuration::Record::Credential
            .decode(std::fs::File::open(path)?)?;
        value.scope.validate()?;
        ensure!(value.signature != [0; 32], "Missing permit signature");
        Ok(value)
    }

    /// Bind one live operation to a fixed deployment and the exact protocol
    /// transcript. The controller checks both MACs and its durable
    /// revocations.
    ///
    /// # Errors
    /// A mismatched publication, tenant, caller, artifact or budget is denied.
    pub fn bind(
        &self,
        service: &str,
        tenant: &str,
        artifact: [u8; 32],
        authorization: [u8; 32],
        demand: Demand,
        input: &[u8],
    ) -> Result<Delegation> {
        let mut claim = self.scope.template();
        ensure!(
            claim.service == service &&
                claim.tenant == tenant &&
                self.scope.artifact == artifact &&
                self.scope.authorization == authorization &&
                claim.demand == Some(demand),
            "Unapproved sealed workload"
        );
        let current = now()?;
        ensure!(
            current < claim.expires_at_ms && !input.is_empty(),
            "Inactive workload"
        );
        let mut signature = claim.expires_at_ms.to_be_bytes().to_vec();
        signature.extend_from_slice(&self.signature);
        claim.operation_id = Uuid::new_v4().as_bytes().to_vec();
        claim.input_sha256 = digest(input).to_vec();
        claim.expires_at_ms =
            claim.expires_at_ms.min(current.saturating_add(120_000));
        Ok(Delegation {
            claim: claim.encode_to_vec(),
            signature,
        })
    }
}

/// Validate the independent issuer after verifying the caller MAC over
/// every dynamic field, including the input digest and fresh operation ID.
pub(super) fn verify(
    authority: &Key,
    claim: &Claim,
    delegation: &[u8],
) -> Result<()> {
    let (end, mac) =
        delegation.split_at_checked(8).context("Truncated permit")?;
    let expires = u64::from_be_bytes(end.try_into()?);
    ensure!(
        claim.profile == "sealed.v1" && claim.expires_at_ms <= expires,
        "Invalid scope"
    );
    let mut template = claim.clone();
    template.input_sha256.clear();
    template.operation_id.clear();
    template.expires_at_ms = expires;
    hmac::verify(
        &authority.0,
        &frame(b"sealed-deployment", &template, &[]),
        mac,
    )
    .map_err(|_| anyhow::anyhow!("Invalid deployment approval"))
}
