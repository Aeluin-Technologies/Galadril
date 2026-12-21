//! An object notification carries no delivery authority. Every attempt must
//! obtain the current decision from the owner of the admission ledger.

use anyhow::Result;
use async_trait::async_trait;
use serde::{Deserialize, Serialize};

/// Stages in a single attempt. Only the final stage acknowledges broker
/// delivery.
#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PermitPhase {
    /// Close an invalid batch without transmitting any record.
    Rejected,
    /// Authorize reading the immutable object.
    Read,
    /// Revalidate the actor and reserve a bounded batch for delivery.
    Publish,
    /// Acknowledge successful publication of the entire object.
    Published,
}

/// Facts from the authenticated object HEAD. This carries a private handle
/// and must not be logged or reconstructed from uploaded records.
#[derive(Serialize)]
pub struct PermitRequest<'a> {
    /// Validated owner tenant.
    pub tenant: &'a str,
    /// Exact production object key.
    pub object_key: &'a str,
    /// Production HTTP validator, including its quoting.
    pub etag: &'a str,
    /// Stored byte length independent of the notification.
    pub size: u64,
    /// Verified media type without transport parameters.
    pub media_type: &'a str,
    /// User verified by the Gateway at admission.
    pub owner: &'a str,
    /// Identity issuer, compared with the admission journal.
    pub issuer: &'a str,
    /// Readers claimed by object metadata. Every grant needs journal
    /// evidence.
    pub viewers: &'a [String],
    /// Server-generated delegation.
    pub delegation_id: &'a str,
    /// Original admission token, including on subsequent checks.
    pub gol_admission: &'a str,
    /// Expected content identity, checked before parsing.
    pub sha256: &'a str,
    /// Fresh per consumer attempt, shared by its phases.
    pub attempt_id: String,
    /// Operation being authorized.
    pub phase: PermitPhase,
}

/// A single pinned route, with the fresh GOL handle returned before read.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DeliveryPermit {
    /// Published logical pipeline.
    pub pipeline_id: String,
    /// Required immutable deployment revision.
    pub revision_id: String,
    /// Exactly one source in the deployment.
    pub source_id: String,
    /// Live handle for downstream authority checks.
    #[serde(default)]
    pub gol_admission: String,
}

impl DeliveryPermit {
    /// Compare only immutable coordinates. Renewal does not change the route.
    #[must_use]
    pub fn same_route(&self, other: &Self) -> bool {
        self.pipeline_id == other.pipeline_id &&
            self.revision_id == other.revision_id &&
            self.source_id == other.source_id
    }
}

/// Gateway authorization boundary for every new delivery attempt.
#[async_trait]
pub trait IngestionPermit: Send + Sync {
    /// A terminal non-delivery is None. A dependency failure or in-progress
    /// promotion must fail the attempt without committing its Kafka offset.
    async fn authorize(
        &self,
        request: &PermitRequest<'_>,
    ) -> Result<Option<DeliveryPermit>>;
}
