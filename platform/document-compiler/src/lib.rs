//! Credential-free document compilation contracts shared by Gateway and
//! workers.
pub mod domain;

#[rustfmt::skip]
#[expect(
    clippy::missing_errors_doc,
    reason = "prost and tonic generate RPC declarations from the document compiler schema"
)]
pub mod proto { include!("generated/galadril.document_compiler.v1.rs"); }

pub mod archive;
pub mod delegation;
pub mod tools;
