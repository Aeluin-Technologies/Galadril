//! Re-admit personal and project records against live GOLC and policy.
//!
//! The request never chooses a storage path, relationship object, destination
//! or purpose. Neither a schema description nor an earlier successful check
//! is accepted as permission to disclose a record.

mod knowledge;
mod policy;
mod provision;
mod schema;
mod service;

pub(crate) use knowledge::Question;
pub(super) use policy::resource;
pub(crate) use policy::{Denied, InstanceOperation};
