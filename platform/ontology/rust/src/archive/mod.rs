//! Authenticated local GOLC archives and permission-checked sparse lookup.

mod builder;
mod container;
mod contract;
#[cfg(test)]
#[path = "../../tests/support/instance_archives.rs"]
mod instance_tests;
pub mod instances;
mod reader;
#[cfg(feature = "remote")]
pub mod remote;
#[cfg(feature = "parser")]
mod writer;

pub use contract::{
    ArchiveError, ArchivePin, Direction, InvariantContractError, Symbol,
};
pub(crate) use contract::{decode, encode};
pub use reader::{ArchiveReader, LocalFile, RangeReader, RangeRequest};
#[cfg(feature = "parser")]
pub use writer::{CompiledArchive, compile_archive};
