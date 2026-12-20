//! Credential-carrying egress remains local to Gateway.
mod configuration;
mod discovery;
mod http;
mod protocol;

pub(crate) use configuration::compose;
