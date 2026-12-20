//! Immutable Linux worker profiles. No network, service clients or
//! credentials.
#![forbid(unsafe_code)]

pub mod workspace;

#[cfg(target_os = "linux")]
mod artifact;
#[cfg(target_os = "linux")]
mod kernel;
#[cfg(target_os = "linux")]
mod sealed;
#[cfg(target_os = "linux")]
mod verdict;

#[cfg(target_os = "linux")]
pub use kernel::restrict_workspace;
#[cfg(target_os = "linux")]
pub use sealed::launch;
#[cfg(target_os = "linux")]
pub use verdict::restrict_verdict;
