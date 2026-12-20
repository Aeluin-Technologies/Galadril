//! Fleet assignments describe data dependencies, never executable entry
//! points.

use std::num::NonZeroU64;

use serde::{Deserialize, Serialize};
use thiserror::Error;

use crate::inference::Backend;
use crate::model::{Requirements, ResourceVector, RuntimeName};

/// Metadata-safe failures suitable for disconnected callers.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum Error {
    /// An identity or signed envelope could not be authenticated.
    #[error("invalid deployment identity")]
    Identity,
    /// Encoding, type, or length was invalid.
    #[error("invalid deployment metadata")]
    Invalid,
    /// A time window, audience or operator policy denied the operation.
    #[error("deployment denied")]
    Denied,
    /// The local runtime lacks the requested capability or capacity.
    #[error("incompatible runtime")]
    Incompatible,
}

/// Provisioned Ed25519 verification key. Never learned from a received grant.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub struct PublicKey(pub(crate) [u8; 32]);

impl From<[u8; 32]> for PublicKey {
    fn from(value: [u8; 32]) -> Self {
        Self(value)
    }
}

/// Operator-enrolled identity, scoped to a single tenant.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Device {
    /// Provisioned tenant.
    pub tenant: RuntimeName,
    /// Individual device key.
    pub key: PublicKey,
}

/// Device assertion made in response to a single-use director challenge.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Inventory {
    /// Operator enrollment.
    pub device: Device,
    /// Unpredictable value retained by the challenger until publication.
    pub challenge: [u8; 32],
    /// Local compute and memory budget.
    pub capacity: ResourceVector,
    /// Installed analytics ABI.
    pub runtime: RuntimeName,
    /// Approved inference ABI, if installed.
    pub inference: Option<RuntimeName>,
}

/// Immutable content address. Size is checked before fetching any bytes.
#[derive(Clone, Copy, Debug, Deserialize, Eq, Hash, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Target {
    pub(crate) sha256: [u8; 32],
    pub(crate) bytes: NonZeroU64,
}

impl Target {
    /// Exact octet length.
    pub fn len_bytes(self) -> u64 {
        self.bytes.get()
    }
}

/// Data-only model for an installed inference engine.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Model {
    /// Must exactly match the locally installed ABI.
    pub engine: RuntimeName,
    /// Immutable model weights.
    pub weights: Target,
}

/// A revision pins its entire dependency closure.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Workload {
    /// Increasing content version independent of authorization sequence.
    pub revision: NonZeroU64,
    /// Required local analytics ABI.
    pub runtime: RuntimeName,
    /// Strictly positive CPU and memory reservation.
    pub resources: Requirements,
    /// Declarative plan with operational constraints.
    pub pipeline: Target,
    /// Authorized GOL source.
    pub ontology: Target,
    /// Optional inference dependency.
    pub model: Option<Model>,
}

/// Director authorization. All times are Unix seconds with exclusive ends.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    /// Exact tenant and device audience.
    pub device: Device,
    /// Monotonic per-device assignment number, including restores.
    pub sequence: NonZeroU64,
    /// Earliest admission.
    pub valid_from: u64,
    /// Hard deadline for each execution, even offline.
    pub execute_until: u64,
    /// Separate deadline for delivering stored results.
    pub export_until: u64,
    /// Authorizes return to the last installed predecessor only.
    pub restore: bool,
    /// Exact immutable content.
    pub workload: Workload,
}

impl Grant {
    /// Rechecks local authority before every admission.
    ///
    /// # Errors
    /// Fails closed for foreign devices, time bounds, ABI or resource
    /// mismatch.
    pub fn admit(&self, inventory: &Inventory, now: u64) -> Result<(), Error> {
        if self.device != inventory.device ||
            !(self.valid_from..self.execute_until).contains(&now) ||
            self.execute_until > self.export_until
        {
            return Err(Error::Denied);
        }
        let work = &self.workload;
        if work.runtime != inventory.runtime ||
            inventory.capacity.after_reserving(work.resources).is_none() ||
            work.model.as_ref().is_some_and(|model| {
                Some(&model.engine) != inventory.inference.as_ref() ||
                    (model.engine.as_str() == Backend::TensorRt.abi() &&
                        !Backend::TensorRt.supports(work.resources))
            })
        {
            return Err(Error::Incompatible);
        }
        Ok(())
    }
}

/// One accepted observation, derived event and trace correlation.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    /// Exact signed grant including its device, tenant and revision.
    pub assignment: Target,
    /// Strictly increasing source clock in nanoseconds.
    pub timestamp_ns: NonZeroU64,
    /// Trusted capture time in Unix seconds.
    pub captured: u64,
    /// Fixed-point input in the pipeline's units.
    pub observation: i32,
    /// Local feature or model output.
    pub score: i32,
    /// GOL result.
    pub event: bool,
    /// OpenTelemetry trace identifier.
    pub trace_id: [u8; 16],
    /// Local evaluation span, without baggage or arbitrary attributes.
    pub span_id: [u8; 8],
    /// Measured evaluation duration, excluding persistence.
    pub duration_ns: u64,
}

impl Record {
    pub(crate) fn validate(&self) -> Result<(), Error> {
        if self.trace_id == [0; 16] || self.span_id == [0; 8] {
            return Err(Error::Invalid);
        }
        Ok(())
    }
}

/// Raw bytes require independent purpose-specific approval.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub enum Purpose {
    /// Local incident investigation.
    Incident,
    /// Operator-requested sensor calibration.
    Calibration,
}

/// Capture class prevents substitution across sensor channels.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub enum Media {
    /// One video sample.
    Video,
    /// One audio window.
    Audio,
    /// One range scan.
    Lidar,
}

/// Separate authorization for one exact capture linked to a signed report.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct RawPermit {
    /// Digest of the signed assignment, including device and tenant.
    pub assignment: Target,
    /// Digest of the original signed observation.
    pub report: Target,
    /// Digest and length of the requested bytes.
    pub payload: Target,
    /// Sensor channel.
    pub media: Media,
    /// Must match independently established local necessity.
    pub purpose: Purpose,
    /// First authorized Unix second.
    pub valid_from: u64,
    /// Exclusive export deadline in Unix seconds.
    pub expires: u64,
}
