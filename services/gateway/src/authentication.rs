//! Private authentication persistence shared by HTTP adapters and integration
//! tests.

mod api;
#[forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]
pub(crate) mod federation;
#[forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]
mod store;

pub use api::router_with_membership;
pub use federation::MembershipWriter;
