//! Gateway application.

#![forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]

pub mod ports;
#[cfg(test)]
pub(crate) mod test_support;
pub mod usecases;
