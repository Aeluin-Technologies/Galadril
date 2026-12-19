//! Owner operations, authenticated compiler bindings and narrowly scoped
//! connector authentication. No plugin command can read a credential.

mod connector;
pub(crate) mod envelope;
mod keyring;
mod service;

pub(crate) use connector::Connector;
pub(crate) use service::{ModelCredential, Output, Receipt, Vault};
