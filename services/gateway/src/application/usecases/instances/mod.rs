//! Live authorization of private plugin data. Activation and workspace are
//! independent dimensions. Neither a selector nor a prior result is a grant.

mod access;
mod graph_search;
mod ranking;
mod read;
mod service;
mod write;

pub(crate) use service::{Installation, InstanceService};

pub(crate) use crate::application::ports::instances::Conflict;
