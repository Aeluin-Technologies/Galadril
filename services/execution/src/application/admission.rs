//! Short FIFO backpressure for concurrent callers of a single-flight class.
//! These permits only regulate contention. The durable ledger is the sole
//! authority for tenant, service, physical and replay limits.
use std::collections::BTreeMap;
use std::time::Duration;

use anyhow::{Context, Result};
use tokio::sync::{Semaphore, SemaphorePermit};
use tokio::time::timeout;

use crate::domain::Policy;

struct Queue {
    active: Semaphore,
    waiting: Semaphore,
}

pub(crate) struct Admission(BTreeMap<String, Queue>);

impl Admission {
    /// Build a separate FIFO per authenticated service. Count only installed
    /// slots even if the configured service ceiling is higher.
    pub fn new(policy: &Policy) -> Self {
        let mut queues = BTreeMap::new();
        for slot in &policy.slots {
            let queue =
                queues.entry(slot.service.clone()).or_insert_with(|| Queue {
                    active: Semaphore::new(0),
                    waiting: Semaphore::new(2),
                });
            if queue.active.available_permits() < policy.per_service {
                queue.active.add_permits(1);
            }
        }
        Self(queues)
    }

    /// Wait before consuming the operation ID. A cancelled wait owns no
    /// reservation and never schedules a second execution.
    pub async fn turn(&self, service: &str) -> Result<SemaphorePermit<'_>> {
        let queue = self.0.get(service).context("Unknown workload")?;
        if let Ok(permit) = queue.active.try_acquire() {
            return Ok(permit);
        }
        let _waiting = queue.waiting.try_acquire()?;
        Ok(timeout(Duration::from_secs(1), queue.active.acquire()).await??)
    }
}

#[cfg(test)]
mod tests {
    use super::{Admission, Policy, Result};

    /// Simultaneous arrivals neither bypass the service ceiling nor prevent
    /// another service from using its own class.
    #[tokio::test]
    async fn bounded_fifo_is_independent_and_cancellation_safe() -> Result<()>
    {
        use crate::domain::{Budget, Profile, Slot};
        let budget = Budget {
            cpu_millis: 500,
            memory_bytes: 4096,
            scratch_bytes: 0,
        };
        let slot = |name: &str, service: &str| Slot {
            name: name.into(),
            service: service.into(),
            profile: Profile::Verdict,
            artifact: [1; 32],
            budget,
        };
        let policy = Policy {
            per_tenant: 1,
            per_service: 1,
            capacity: budget,
            slots: vec![
                slot("one", "a"),
                slot("two", "a"),
                slot("three", "b"),
            ],
        };
        policy.validate()?;
        let admission = Admission::new(&policy);
        assert!(admission.turn("unknown").await.is_err());
        let first = admission.turn("a").await?;
        let _other = admission.turn("b").await?;
        let mut earlier = Box::pin(admission.turn("a"));
        let mut later = Box::pin(admission.turn("a"));
        tokio::select! {
            biased;
            _ = &mut earlier => anyhow::bail!("Service cap exceeded"),
            _ = &mut later => anyhow::bail!("Service cap exceeded"),
            overflow = admission.turn("a") => assert!(overflow.is_err()),
        }
        drop(first);
        tokio::select! {
            biased;
            _ = &mut later => anyhow::bail!("Skipped earlier request"),
            permit = &mut earlier => drop(permit?),
        }
        drop(later);
        drop(admission.turn("a").await?);
        Ok(())
    }
}
