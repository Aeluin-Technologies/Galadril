//! Private durable publication over host-verified canonical records.
//!
//! The application port owns live admission. PostgreSQL owns a bounded
//! journal per publication domain. Returned values are private state, never
//! authority for delivery. Installation is an explicit operator action.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod application;
mod binding;
mod effect;
mod maintenance;
mod postgres;
mod receipt;
mod transition;

pub use application::*;
pub use binding::*;
pub use effect::{PgCoupled, PgEffect};
pub use maintenance::{Maintenance, MaintenancePermit};
pub use postgres::{Current, PgCurrentWrite, PgJournal, admit_current};
