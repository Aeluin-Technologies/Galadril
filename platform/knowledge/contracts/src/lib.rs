//! Strict admission of one private scalar selection calculation.
//! No operation here authenticates a caller or authorizes a live effect.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod invariants;
mod limits;
mod model;
mod operation;

pub use galadril_ontology::authorization::{Clearance, Flow};
pub use galadril_ontology::connection::Bounds;
pub use galadril_ontology::knowledge::{Identity, Partition};
pub use galadril_ontology::{
    Classification, ModuleVersion, QualifiedName, SymbolRef, Version,
};
pub use limits::Limits;
pub use model::*;
pub use operation::*;

#[cfg(test)]
mod tests;
