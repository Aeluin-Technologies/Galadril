//! Private transport, operating system and persistence boundaries.
pub(crate) mod grpc;
mod journal;
mod local;
#[cfg(target_os = "linux")]
pub(crate) mod slot;
