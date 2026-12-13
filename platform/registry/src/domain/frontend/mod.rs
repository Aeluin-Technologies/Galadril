//! Versioned declarative frontend metadata for an operator-approved release.

mod business_context;
mod descriptor;
mod vocabulary;

pub use business_context::{
    BusinessContext, VaultKind, VaultPurpose, VaultRequirement,
};
pub use descriptor::{FrontendDescriptor, FrontendPermission};
pub(crate) use descriptor::{FrontendIcon, MAX_DESCRIPTOR_BYTES};
pub(crate) use vocabulary::plain_text;
