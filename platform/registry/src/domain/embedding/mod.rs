//! Operator-approved vector spaces with exact, independent encoder identities.

mod catalog;
mod identity;
mod profile;

pub use catalog::EmbeddingCatalog;
pub use identity::canonical_sha256;
pub use profile::{EmbeddingProfile, EncoderProfile};
