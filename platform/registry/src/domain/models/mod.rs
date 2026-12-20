//! Versioned model configuration and immutable execution receipts.

mod contract;
mod execution;
mod plan;
mod profile;

pub use contract::{
    Authentication, Capability, ModelArtifact, ModelDefinition,
    ModelRequirement, ProviderConnection,
};
pub(crate) use contract::{digest, name};
pub use execution::{ModelExecution, Origin};
pub use plan::{ExecutionTarget, ModelPlan, ModelRoute};
pub use profile::{LocalDeployment, ModelProfile};
