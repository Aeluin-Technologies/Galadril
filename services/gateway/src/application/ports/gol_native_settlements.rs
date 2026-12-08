//! Durable authorization boundary for a single native broker notification.

use anyhow::Result;
use uuid::Uuid;

/// Maximum lifetime of the original unresolved native permit.
pub(crate) const NATIVE_PENDING_SECONDS: u32 = 30;

/// The verified handoff and original effect completion scope.
pub(crate) struct NativePermitReservation<'a> {
    pub tenant: &'a str,
    pub command: Uuid,
    pub attempt: u32,
    pub command_proof_hash: [u8; 32],
    pub request_hash: [u8; 32],
    pub authorization: &'a str,
}

/// Positive authority can cross the boundary only after the commit is known.
pub(crate) enum NativeSettlement {
    Confirmed(String),
    Rejected,
    Denied,
}

#[async_trait::async_trait]
pub(crate) trait NativeSettlements: Send + Sync {
    /// Reserves one exact permit before returning it to the broker sender.
    async fn reserve(
        &self,
        permit: NativePermitReservation<'_>,
    ) -> Result<bool>;

    /// Records a known disposition or replays the original positive receipt.
    async fn complete(
        &self,
        tenant: &str,
        request_hash: [u8; 32],
        succeeded: bool,
    ) -> Result<NativeSettlement>;
}
