//! Fixed-shape inference for hosts that cannot allocate unbounded tensors.

use serde::{Deserialize, Serialize};

use super::deployment::Error;
use super::model::Requirements;

/// Execution provider selected by the installed ABI and signed reservation.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Backend {
    /// Portable ONNX Runtime CPU kernels.
    Cpu,
    /// ONNX Runtime TensorRT provider on an enrolled GPU.
    TensorRt,
}

impl Backend {
    /// Versioned ABI advertised in a signed inventory.
    #[must_use]
    pub const fn abi(self) -> &'static str {
        match self {
            Self::Cpu => "onnx.f32.v1",
            Self::TensorRt => "tensorrt.f32.v1",
        }
    }

    /// Accelerator work requires both compute and memory reservations.
    #[must_use]
    pub fn supports(self, budget: Requirements) -> bool {
        self == Self::Cpu || budget.reserves_accelerator()
    }
}

/// One contiguous tensor of at most 16 MiB in float32 representation.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(try_from = "Vec<usize>")]
pub struct Shape(Vec<usize>);

impl TryFrom<Vec<usize>> for Shape {
    type Error = Error;

    fn try_from(dims: Vec<usize>) -> Result<Self, Error> {
        if !(1..=8).contains(&dims.len()) ||
            !matches!(
                dims.iter().try_fold(1usize, |n, &d| n.checked_mul(d)),
                Some(1..=4_194_304)
            )
        {
            return Err(Error::Incompatible);
        }
        Ok(Self(dims))
    }
}

impl Shape {
    /// Dimensions in model order.
    #[must_use]
    pub fn dimensions(&self) -> &[usize] {
        &self.0
    }

    /// Exact number of contiguous values.
    #[must_use]
    pub fn elements(&self) -> usize {
        self.0.iter().product()
    }
}

/// A preloaded float32 session. The consumer borrows outputs before the
/// provider recycles its storage, without retaining a host buffer.
pub trait TensorSession {
    /// Provider errors include layout mismatches and invalid values.
    type Error;

    /// Exact input and output layouts after staging.
    fn shapes(&self) -> (&Shape, &Shape);

    /// Runs one sample using the installed execution provider.
    ///
    /// # Errors
    /// Rejects an incompatible tensor or a failed provider or consumer.
    fn run<R>(
        &mut self,
        input: &[f32],
        read: impl FnOnce(&[f32]) -> Result<R, Self::Error>,
    ) -> Result<R, Self::Error>;
}
