//! Registry client, storage, and canonical semantic validation.

#![forbid(
    clippy::cast_possible_wrap,
    clippy::cast_sign_loss,
    clippy::indexing_slicing,
    clippy::string_slice,
    clippy::mem_forget,
    clippy::disallowed_methods,
    clippy::disallowed_types
)]
#![deny(missing_docs)]
#![forbid(clippy::missing_panics_doc, clippy::missing_safety_doc)]

#[forbid(clippy::missing_errors_doc)]
pub mod adapters;
#[forbid(clippy::missing_errors_doc)]
pub mod application;

/// Registry entities and invariants for GOL, pipelines, and executable
/// releases.
#[forbid(clippy::missing_errors_doc)]
pub mod domain {
    pub mod acquisition;
    pub(crate) mod activation;
    pub mod analytics;
    pub mod authoring;
    pub mod capabilities;
    pub mod composition;
    pub mod embedding;
    pub mod frontend;
    pub mod gol;
    pub mod identity;
    pub mod ingestion;
    mod installation;
    pub mod marketplace;
    pub(crate) mod mcp_capability;
    pub mod models;
    pub(crate) mod ontology_binding;
    pub(crate) mod plugin_archive;
    pub(crate) mod plugin_manifest;
    pub(crate) mod resource_capability;
    pub mod semantics;
    /// Reviewed declarative source plugin contracts.
    pub mod source_plugin;
    pub mod source_release;
    pub mod source_schema;
    pub mod state;

    // Preserve the original import for existing clients.
    pub use crate::application::registry::{
        PipelineView, PutPipeline, Registry, TenantView,
    };
}

pub use adapters::{deployment_file, grpc};
pub use domain::{
    analytics, authoring, capabilities, composition, gol, semantics,
    source_release, source_schema, state,
};

/// Original entry point for GOL publication use cases and their contracts.
pub mod gol_service {
    pub use crate::application::gol::*;
    pub use crate::application::ports::publication::MetadataProvisioner;
    pub use crate::domain::gol::{GolPackageOrigin, symbol_key};
}

/// Original entry point for versioned storage adapters and their contracts.
pub mod storage {
    pub use crate::adapters::lakefs::{
        LakeFsConfig, LakeFsStore, S3Config, S3TenantDirectory, valid_segment,
    };
    pub use crate::application::ports::revision::{
        RevisionStore, Snapshot, TenantPage, TenantSnapshot,
    };
    pub use crate::domain::identity::{valid_revision, valid_tenant};
}

#[rustfmt::skip]
#[expect(
    clippy::clone_on_ref_ptr,
    clippy::allow_attributes,
    clippy::allow_attributes_without_reason,
    missing_docs,
    clippy::missing_errors_doc,
    reason = "prost and tonic generate RPC declarations from the Registry schema"
)]
pub mod proto {
    include!("generated/galadril.registry.v1.rs");
}
