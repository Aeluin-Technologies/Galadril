//! Registry client, storage, and canonical semantic validation.

#![deny(missing_docs)]
#![forbid(clippy::missing_panics_doc, clippy::missing_safety_doc)]

// Generated RPC methods lack error sections, so apply this lint only to
// authored modules.
macro_rules! documented_modules {
    ($($module:item)*) => {
        $(#[forbid(clippy::missing_errors_doc)] $module)*
    };
}

documented_modules! {
    pub mod authoring;
    mod authoring_service;
    pub mod capabilities;
    mod capability_service;
    pub mod composition;
    pub mod deployment_file;
    pub mod domain;
    pub mod gol;
    pub mod gol_service;
    pub mod grpc;
    mod mcp_capability;
    mod resource_capability;
    pub mod semantics;
    pub mod source_release;
    pub mod source_schema;
    pub mod state;
    pub mod storage;
}

#[rustfmt::skip]
#[allow(missing_docs)]
#[expect(
    clippy::missing_errors_doc,
    reason = "prost and tonic generate RPC declarations from the Registry schema"
)]
pub mod proto {
    include!("generated/galadril.registry.v1.rs");
}
