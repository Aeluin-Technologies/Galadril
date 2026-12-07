//! System wall time for application scheduling.

use chrono::{DateTime, Utc};

use crate::ports::Clock;

/// The default UTC clock used when Vision runs outside a test harness.
pub struct SystemClock;

impl Clock for SystemClock {
    fn now(&self) -> DateTime<Utc> {
        Utc::now()
    }
}
