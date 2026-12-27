//! Private GOL maintenance for one dependency-closed visibility domain.
//!
//! The trusted host supplies complete authenticated cuts after validating
//! selection, mapping, evidence, historical and current policy. An engine
//! result alone never grants admission, publication or disclosure.
mod frame;
mod lineage;
mod state;
mod transition;

#[cfg(test)]
mod tests;

pub use lineage::Explanation;
pub use state::{Cut, State};
pub use transition::{Delta, Strategy};
