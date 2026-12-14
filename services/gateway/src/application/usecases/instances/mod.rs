//! Live authorization of plugin data. Activation and workspace are
//! independent dimensions. Neither a selector nor a prior result is a grant.

mod access;
mod document_import;
mod document_sources;
mod graph_search;
mod migration;
mod model_fields;
mod ranking;
mod read;
mod reservation;
mod service;
mod write;

pub(crate) use document_sources::DocumentOrigin;
pub(crate) use service::{Installation, InstanceService};

pub(crate) use crate::application::ports::instances::Conflict;
