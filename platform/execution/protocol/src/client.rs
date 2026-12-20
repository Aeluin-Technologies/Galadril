//! Workload-side client and Gateway-only authorization adapter.
use std::io::Read;
use std::path::Path;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use anyhow::{Context, Result, ensure};
use prost::Message;
use serde::{Deserialize, Serialize};
use tonic::transport::{Channel, Endpoint};
use uuid::Uuid;

use crate::proto::execution_client::ExecutionClient;
use crate::proto::{Claim, Demand};
use crate::{Key, MAX_RPC, digest};

/// Only the trusted issuer reads this versioned deployment binding.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Approval {
    service: String,
    profile: String,
    artifact: [u8; 32],
    cpu_millis: u64,
    memory_bytes: u64,
    scratch_bytes: u64,
    lifetime_ms: u64,
}

/// Opaque transport across the existing live Gateway callback.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Delegation {
    claim: Vec<u8>,
    signature: Vec<u8>,
}

impl Approval {
    /// Load a bounded operator-owned binding and verify the intended audience.
    ///
    /// # Errors
    /// Malformed, stale-format or incorrectly scoped bindings fail closed.
    pub fn load(path: &Path, service: &str, profile: &str) -> Result<Self> {
        let mut bytes = Vec::new();
        std::fs::File::open(path)?
            .take(4097)
            .read_to_end(&mut bytes)?;
        ensure!(bytes.len() <= 4096, "Oversized approval");
        let value: Self = serde_json::from_slice(&bytes)?;
        ensure!(
            value.service == service &&
                value.profile == profile &&
                value.artifact != [0; 32] &&
                value.memory_bytes != 0 &&
                value.cpu_millis != 0 &&
                (1..=120_000).contains(&value.lifetime_ms),
            "Invalid binding"
        );
        Ok(value)
    }

    /// Issue only after the owner has admitted the exact object and action.
    ///
    /// # Errors
    /// Missing scope and unusable clocks prohibit issuing a grant.
    pub fn issue(
        &self,
        issuer: &Key,
        tenant: &str,
        authorization: &[u8],
        input: [u8; 32],
    ) -> Result<Delegation> {
        ensure!(
            !tenant.is_empty() && !authorization.is_empty(),
            "Missing authority"
        );
        let expires_at_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)?
            .checked_add(Duration::from_millis(self.lifetime_ms))
            .context("Invalid expiry")?
            .as_millis()
            .try_into()?;
        let claim = Claim {
            tenant: tenant.into(),
            service: self.service.clone(),
            profile: self.profile.clone(),
            operation_id: Uuid::new_v4().as_bytes().to_vec(),
            artifact_sha256: self.artifact.to_vec(),
            authorization_sha256: digest(authorization).to_vec(),
            input_sha256: input.to_vec(),
            expires_at_ms,
            demand: Some(Demand {
                cpu_millis: self.cpu_millis,
                memory_bytes: self.memory_bytes,
                scratch_bytes: self.scratch_bytes,
            }),
        };
        Ok(Delegation {
            signature: issuer.delegate(&claim),
            claim: claim.encode_to_vec(),
        })
    }
}

/// Caller holds no provisioning credentials or cluster privileges.
pub struct Client {
    caller: Key,
    service: &'static str,
    profile: &'static str,
    connection: ExecutionClient<Channel>,
}

fn unexpired(claim: &Claim) -> Result<()> {
    let now = SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis();
    let remaining = u128::from(claim.expires_at_ms).checked_sub(now);
    ensure!(
        remaining.is_some_and(|ms| (1..=120_000).contains(&ms)),
        "Stale execution grant"
    );
    Ok(())
}

impl Client {
    /// Pin a single private endpoint. The workload mesh owns mTLS.
    ///
    /// # Errors
    /// Invalid endpoints, missing keys or transport failures abort startup.
    pub async fn connect(
        endpoint: &str,
        service: &'static str,
        profile: &'static str,
        key: &Path,
    ) -> Result<Self> {
        let caller = Key::load(key)?;
        let channel = Endpoint::from_shared(endpoint.to_owned())?
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(125))
            .connect()
            .await?;
        Ok(Self {
            caller,
            service,
            profile,
            connection: ExecutionClient::new(channel)
                .max_decoding_message_size(MAX_RPC)
                .max_encoding_message_size(MAX_RPC),
        })
    }

    /// Submit only the bytes authorized for this exact tenant and profile.
    ///
    /// # Errors
    /// A denied operation, missing receipt, or mismatched scope yields no
    /// output.
    pub async fn run(
        &self,
        tenant: &str,
        grant: Delegation,
        input: Vec<u8>,
    ) -> Result<Vec<u8>> {
        ensure!(
            grant.claim.len() <= 2048 && grant.signature.len() == 32,
            "Invalid authority"
        );
        let claim = Claim::decode(grant.claim.as_slice())?;
        unexpired(&claim)?;
        ensure!(
            claim.tenant == tenant &&
                claim.service == self.service &&
                claim.profile == self.profile &&
                claim.input_sha256.as_slice() == digest(&input),
            "Scope changed"
        );
        let request =
            self.caller.request(claim.clone(), grant.signature, input);
        let response =
            self.connection.clone().run(request).await?.into_inner();
        self.caller.verify_receipt(&claim, &response)?;
        unexpired(&claim)?;
        Ok(response.output)
    }
}

/// Select the dedicated execution deployment. A configured endpoint can
/// never downgrade to an in-process backend when that endpoint fails.
///
/// # Errors
/// Reject empty, malformed and missing mandatory endpoint settings.
pub fn configured_endpoint() -> Result<Option<String>> {
    match std::env::var("GALADRIL_EXECUTION_ENDPOINT") {
        Ok(value) => {
            ensure!(!value.is_empty(), "Missing private endpoint");
            Ok(Some(value))
        },
        Err(std::env::VarError::NotPresent)
            if std::env::var_os("GALADRIL_EXECUTION_REQUIRED").is_none() =>
        {
            Ok(None)
        },
        Err(error) => Err(error.into()),
    }
}
