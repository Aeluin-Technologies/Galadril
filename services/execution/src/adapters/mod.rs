//! Private transport, operating system and persistence boundaries.
pub(crate) mod grpc;
pub(crate) mod journal;
pub(crate) mod local;
#[cfg(target_os = "linux")]
pub(crate) mod slot;
