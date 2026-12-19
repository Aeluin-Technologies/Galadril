//! Model administration and authenticated inference within the control plane.
mod administration;
pub(crate) mod execution;
mod service;

pub(crate) use administration::{AdminAction, CredentialCommand};
pub(crate) use execution::{ModelRequest, RuntimeInput};
pub(crate) use service::ModelService;
