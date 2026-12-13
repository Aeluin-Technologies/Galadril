//! Credential-free document compilation contracts shared by Gateway and
//! workers.

#![forbid(clippy::missing_panics_doc, clippy::missing_safety_doc)]

#[forbid(clippy::missing_errors_doc)]
pub mod domain;

#[rustfmt::skip]
#[expect(
    clippy::clone_on_ref_ptr,
    clippy::allow_attributes,
    clippy::allow_attributes_without_reason,
    clippy::missing_errors_doc,
    reason = "prost and tonic generate RPC declarations from the document compiler schema"
)]
pub mod proto { include!("generated/galadril.document_compiler.v1.rs"); }

#[forbid(clippy::missing_errors_doc)]
pub mod archive;
#[forbid(clippy::missing_errors_doc)]
pub mod delegation;
#[forbid(clippy::missing_errors_doc)]
pub mod tools;
