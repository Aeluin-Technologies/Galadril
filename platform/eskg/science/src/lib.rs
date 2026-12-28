//! Private admission of a finite, independently replayed study into ESKG.
//! Publication never confers a grant, certifies empirical truth or asserts
//! a causal edge. The trusted owner must authorize the entire study anew.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod admission;
mod dossier;
mod guards;
mod review;

pub use admission::{Permit, Verified};
pub use dossier::Dossier;
pub use guards::{Guards, Obligation};
pub use review::Slot;
