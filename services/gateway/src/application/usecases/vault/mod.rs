//! Owner operations on private values. Only an authenticated human disclosure
//! can return raw bytes. A trusted host service can derive scoped pseudonyms.

pub(crate) mod envelope;
mod keyring;
mod service;

pub(crate) use service::{Output, Receipt, Vault};
