//! Retain the calculation boundary while a trusted worker performs I/O.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use tokio::sync::OwnedMutexGuard;
use uuid::Uuid;

struct Permit {
    tenant: Box<str>,
    calculation: Box<str>,
    invalid: Arc<AtomicBool>,
    expires: Instant,
    completed: bool,
    purpose: PermitPurpose,
    _boundary: OwnedMutexGuard<()>,
}

enum PermitPurpose {
    Worker(Option<String>),
    Attachment {
        state: ReceiverState,
        deadline: Instant,
    },
}

enum ReceiverState {
    Offered,
    Claimed,
    Finished,
}

/// Monotonic conversion of the signed receiver deadline at permit issuance.
pub(super) struct AttachmentWindow {
    pub now: Instant,
    pub deadline: Instant,
}

/// The authenticated receiver claims once and confirms terminal work once.
pub(super) enum ReceiverAction {
    Consume,
    Finish,
}

impl Drop for Permit {
    fn drop(&mut self) {
        // Unknown outcomes must invalidate before the exclusion guard drops.
        if !self.completed {
            self.invalid.store(true, Ordering::Release);
        }
    }
}

/// A lost response or worker never turns an uncertain calculation into a new
/// one. The registry bounds retained guards independently of worker traffic.
pub(super) struct Permits {
    entries: Mutex<HashMap<Uuid, Permit>>,
    capacity: usize,
    lifetime: Duration,
}

pub(super) struct CompletedPermit {
    pub native_authorization: Option<String>,
}

impl Permits {
    pub fn new(capacity: usize, lifetime: Duration) -> Result<Self> {
        ensure!(
            (1..=1024).contains(&capacity) &&
                lifetime > Duration::ZERO &&
                lifetime <= Duration::from_secs(120),
            "Invalid GOL effect bounds"
        );
        Ok(Self {
            entries: Mutex::new(HashMap::with_capacity(capacity)),
            capacity,
            lifetime,
        })
    }

    /// Ownership of the guard prevents another input from racing the actual
    /// I/O.
    pub fn begin(
        &self,
        tenant: &str,
        calculation: &str,
        invalid: Arc<AtomicBool>,
        boundary: OwnedMutexGuard<()>,
        now: Instant,
        native_authorization: Option<String>,
    ) -> Result<String> {
        let (token, ()) = self.begin_with(
            tenant,
            calculation,
            invalid,
            boundary,
            now,
            |_| Ok((PermitPurpose::Worker(native_authorization), ())),
        )?;
        Ok(token)
    }

    /// Mints one attachment grant for a permit that the worker cannot settle
    /// successfully until the independently authenticated receiver finishes.
    pub fn begin_attachment(
        &self,
        tenant: &str,
        calculation: &str,
        invalid: Arc<AtomicBool>,
        boundary: OwnedMutexGuard<()>,
        window: AttachmentWindow,
        issue: impl FnOnce(Uuid) -> Result<String>,
    ) -> Result<(String, String)> {
        ensure!(
            window.deadline > window.now,
            "GOL attachment receiver window unavailable"
        );
        self.begin_with(
            tenant,
            calculation,
            invalid,
            boundary,
            window.now,
            |id| {
                Ok((
                    PermitPurpose::Attachment {
                        state: ReceiverState::Offered,
                        deadline: window.deadline,
                    },
                    issue(id)?,
                ))
            },
        )
    }

    fn begin_with<T>(
        &self,
        tenant: &str,
        calculation: &str,
        invalid: Arc<AtomicBool>,
        boundary: OwnedMutexGuard<()>,
        now: Instant,
        prepare: impl FnOnce(Uuid) -> Result<(PermitPurpose, T)>,
    ) -> Result<(String, T)> {
        ensure!(
            !tenant.is_empty() &&
                tenant.len() <= 128 &&
                !calculation.is_empty() &&
                calculation.len() <= 128 &&
                !invalid.load(Ordering::Acquire),
            "GOL effect unavailable"
        );
        let mut entries = self
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        entries.retain(|_, permit| now < permit.expires);
        ensure!(entries.len() < self.capacity, "GOL effect capacity reached");
        let id = Uuid::new_v4();
        let Entry::Vacant(slot) = entries.entry(id) else {
            anyhow::bail!("GOL effect unavailable");
        };
        let (purpose, output) = prepare(id)?;
        slot.insert(Permit {
            tenant: tenant.into(),
            calculation: calculation.into(),
            invalid,
            expires: now
                .checked_add(self.lifetime)
                .context("GOL effect lifetime unavailable")?,
            completed: false,
            purpose,
            _boundary: boundary,
        });
        Ok((id.simple().to_string(), output))
    }

    /// Only the authenticated scope can complete its own pending effect.
    pub fn complete(
        &self,
        token: &str,
        tenant: &str,
        calculation: &str,
        succeeded: bool,
        now: Instant,
    ) -> Result<Option<CompletedPermit>> {
        if token.len() != 32 ||
            !token.bytes().all(|value| value.is_ascii_hexdigit())
        {
            return Ok(None);
        }
        let Ok(id) = Uuid::parse_str(token) else {
            return Ok(None);
        };
        let mut entries = self
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        let Entry::Occupied(slot) = entries.entry(id) else {
            return Ok(None);
        };
        let permit = slot.get();
        if permit.tenant.as_ref() != tenant ||
            permit.calculation.as_ref() != calculation
        {
            return Ok(None);
        }
        let live = now < permit.expires;
        if live &&
            matches!(
                (&permit.purpose, succeeded),
                (
                    PermitPurpose::Attachment {
                        state: ReceiverState::Claimed,
                        ..
                    },
                    _
                ) | (
                    PermitPurpose::Attachment {
                        state: ReceiverState::Offered,
                        ..
                    },
                    true
                )
            )
        {
            return Ok(None);
        }
        let mut permit = slot.remove();
        if succeeded && live {
            // Disarm the drop guard only after recording a known successful
            // outcome.
            permit.completed = true;
        }
        let outcome = live.then(|| CompletedPermit {
            native_authorization: match (&mut permit.purpose, permit.completed)
            {
                (PermitPurpose::Worker(authorization), true) => {
                    authorization.take()
                },
                _ => None,
            },
        });
        drop(permit);
        Ok(outcome)
    }

    /// Changes only the matching signed permit. The original owner remains
    /// responsible for ordinary effect completion after positive settlement.
    pub fn attachment_receiver(
        &self,
        id: Uuid,
        action: ReceiverAction,
        now: Instant,
    ) -> Result<bool> {
        let mut entries = self
            .entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        entries.retain(|_, permit| now < permit.expires);
        let Some(permit) = entries.get_mut(&id) else {
            return Ok(false);
        };
        if permit.invalid.load(Ordering::Acquire) {
            return Ok(false);
        }
        let PermitPurpose::Attachment { state, deadline } =
            &mut permit.purpose
        else {
            return Ok(false);
        };
        if now >= *deadline {
            return Ok(false);
        }
        *state = match (&*state, action) {
            (ReceiverState::Offered, ReceiverAction::Consume) => {
                ReceiverState::Claimed
            },
            (ReceiverState::Claimed, ReceiverAction::Finish) => {
                ReceiverState::Finished
            },
            _ => return Ok(false),
        };
        Ok(true)
    }

    /// Expiration poisons retained state before allowing queued requests to
    /// run.
    pub fn reap(&self, now: Instant) -> Result<()> {
        self.entries
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?
            .retain(|_, permit| now < permit.expires);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pending_native_authorization_is_released_only_on_confirmed_completion()
    -> Result<()> {
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let now = Instant::now();
        for (succeeded, finished_at, expected) in [
            (true, now, Some("signed-baseline")),
            (false, now, None),
            (true, now + Duration::from_secs(31), None),
        ] {
            let gate = Arc::new(tokio::sync::Mutex::new(()));
            let invalid = Arc::new(AtomicBool::new(false));
            let permit = permits.begin(
                "tenant",
                "calculation",
                Arc::clone(&invalid),
                Arc::clone(&gate).try_lock_owned()?,
                now,
                Some("signed-baseline".into()),
            )?;
            assert!(
                permits
                    .complete(&permit, "other", "calculation", true, now)?
                    .is_none()
            );
            assert!(gate.try_lock().is_err());
            let completed = permits.complete(
                &permit,
                "tenant",
                "calculation",
                succeeded,
                finished_at,
            )?;
            assert_eq!(
                completed
                    .and_then(|outcome| outcome.native_authorization)
                    .as_deref(),
                expected
            );
            assert_eq!(invalid.load(Ordering::Acquire), expected.is_none());
            assert!(gate.try_lock().is_ok());
            assert!(
                permits
                    .complete(&permit, "tenant", "calculation", true, now)?
                    .is_none()
            );
        }
        Ok(())
    }
}

#[cfg(test)]
mod receiver_tests {
    use super::*;

    #[test]
    fn receiver_claim_prevents_worker_release_until_positive_settlement()
    -> Result<()> {
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let now = Instant::now();
        let gate = Arc::new(tokio::sync::Mutex::new(()));
        let invalid = Arc::new(AtomicBool::new(false));
        let (token, grant) = permits.begin_attachment(
            "tenant",
            "calculation",
            Arc::clone(&invalid),
            Arc::clone(&gate).try_lock_owned()?,
            AttachmentWindow {
                now,
                deadline: now + Duration::from_secs(20),
            },
            |id| Ok(id.simple().to_string()),
        )?;
        let id = Uuid::parse_str(&grant)?;
        assert!(!permits.attachment_receiver(
            id,
            ReceiverAction::Finish,
            now
        )?);
        assert!(
            permits
                .complete(&token, "tenant", "calculation", true, now)?
                .is_none()
        );
        assert!(gate.try_lock().is_err());
        assert!(permits.attachment_receiver(
            id,
            ReceiverAction::Consume,
            now
        )?);
        assert!(!permits.attachment_receiver(
            id,
            ReceiverAction::Consume,
            now
        )?);
        for succeeded in [true, false] {
            assert!(
                permits
                    .complete(&token, "tenant", "calculation", succeeded, now)?
                    .is_none()
            );
            assert!(gate.try_lock().is_err());
        }
        assert!(permits.attachment_receiver(
            id,
            ReceiverAction::Finish,
            now
        )?);
        assert!(!permits.attachment_receiver(
            id,
            ReceiverAction::Finish,
            now
        )?);
        assert!(
            permits
                .complete(&token, "tenant", "calculation", true, now)?
                .is_some()
        );
        assert!(gate.try_lock().is_ok());
        assert!(!invalid.load(Ordering::Acquire));
        assert!(!permits.attachment_receiver(
            id,
            ReceiverAction::Consume,
            now
        )?);
        Ok(())
    }

    #[test]
    fn expired_receiver_cannot_revive_a_poisoned_owner() -> Result<()> {
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let now = Instant::now();
        let gate = Arc::new(tokio::sync::Mutex::new(()));
        let invalid = Arc::new(AtomicBool::new(false));
        let (_, grant) = permits.begin_attachment(
            "tenant",
            "calculation",
            Arc::clone(&invalid),
            Arc::clone(&gate).try_lock_owned()?,
            AttachmentWindow {
                now,
                deadline: now + Duration::from_secs(20),
            },
            |id| Ok(id.simple().to_string()),
        )?;
        let id = Uuid::parse_str(&grant)?;
        assert!(permits.attachment_receiver(
            id,
            ReceiverAction::Consume,
            now
        )?);
        assert!(!permits.attachment_receiver(
            id,
            ReceiverAction::Finish,
            now + Duration::from_secs(20)
        )?);
        assert!(gate.try_lock().is_err());
        assert!(!permits.attachment_receiver(
            id,
            ReceiverAction::Finish,
            now + Duration::from_secs(30)
        )?);
        assert!(invalid.load(Ordering::Acquire));
        assert!(gate.try_lock().is_ok());
        Ok(())
    }
}
