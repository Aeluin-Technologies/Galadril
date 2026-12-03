//! Registry client, storage, and canonical semantic validation.

#![deny(missing_docs)]

pub mod authoring;
mod authoring_service;
pub mod composition;
pub mod deployment_file;
pub mod domain;
pub mod gol;
pub mod gol_service;
pub mod grpc;
pub mod semantics;
pub mod state;
pub mod storage;

#[rustfmt::skip]
#[allow(missing_docs, clippy::all)]
#[expect(
    clippy::missing_errors_doc,
    reason = "prost and tonic generate RPC declarations from the Registry schema"
)]
pub mod proto {
    include!("generated/galadril.registry.v1.rs");
}
