//! Private S3 snapshots and atomic publication of GOLC generations.

mod cache;
mod contract;
pub mod instances;
mod publication;
mod s3;
mod snapshot;
mod store;

#[cfg(feature = "export")]
pub use contract::RemoteDescriptionError;
pub use contract::{
    DiskCache, Generation, PublicationProvenance, ReadMetrics, RemoteError,
    RemoteOptions,
};
pub use publication::Cleanup;
#[cfg(feature = "parser")]
pub use publication::Staged;
pub use snapshot::RemoteArchive;
pub use store::RemoteStore;
