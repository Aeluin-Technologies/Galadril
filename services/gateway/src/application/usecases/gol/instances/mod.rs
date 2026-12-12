//! Re-admit owner-scoped records against the active GOLC and live policy.
//!
//! The request never chooses a storage path, relationship object, destination
//! or purpose. Neither a schema description nor an earlier successful check
//! is accepted as permission to disclose a record.

mod policy;
mod schema;
mod service;

pub(super) use policy::resource;
pub(crate) use policy::{Denied, InstanceOperation};
