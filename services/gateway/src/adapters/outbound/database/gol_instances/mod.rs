//! Transactional instance ledger, live indexes and Library links. The
//! archive trigger fires only for a newly inserted, committed revision.

mod knowledge;
mod ledger;
mod links;
mod migration;
mod store;

pub use store::PgInstanceStore;
pub(super) use store::scoped_transaction;
