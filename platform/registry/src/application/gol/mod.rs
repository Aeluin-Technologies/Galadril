//! GOL source, compilation, publication, and pipeline binding use cases.

mod bindings;
mod contracts;
mod linkage;
mod service;

pub use contracts::{
    GolCompileApproval, GolDependency, GolDependencyPreview, GolPublication,
    GolPublicationConfig, GolSummary, GolValidation, GolWorkspace,
    SaveGolOntology,
};
pub(crate) use service::PublicationCycle;
