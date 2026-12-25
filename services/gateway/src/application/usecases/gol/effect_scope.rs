//! Retain the calculation boundary while a trusted worker performs I/O.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use tokio::sync::OwnedMutexGuard;
use uuid::Uuid;

// Vision can wait up to 35 seconds for the already completed HTTP request.
const NATIVE_SETTLEMENT_REPLAY_WINDOW: Duration = Duration::from_secs(60);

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
    DurableNative,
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

struct PermitIssue {
    id: Uuid,
    now: Instant,
}

/// Monotonic conversion of the signed receiver deadline at permit issuance.
#[derive(Clone, Copy)]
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

struct SettledNative {
    tenant: Box<str>,
    calculation: Box<str>,
    invalid: Arc<AtomicBool>,
    expires: Instant,
    authorization: String,
}

impl SettledNative {
    fn live(&self, now: Instant) -> bool {
        now < self.expires && !self.invalid.load(Ordering::Acquire)
    }
}

struct PermitRecords {
    active: HashMap<Uuid, Permit>,
    settled: HashMap<Uuid, SettledNative>,
}

impl PermitRecords {
    fn reap(&mut self, now: Instant) {
        self.active.retain(|_, permit| now < permit.expires);
        self.settled.retain(|_, record| record.live(now));
    }
}

/// A lost response or worker never turns an uncertain calculation into a new
/// one. The registry bounds retained guards independently of worker traffic.
pub(super) struct Permits {
    records: Mutex<PermitRecords>,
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
            records: Mutex::new(PermitRecords {
                active: HashMap::with_capacity(capacity),
                settled: HashMap::new(),
            }),
            capacity,
            lifetime,
        })
    }

    /// Requires the full worker I/O window after all authorization and
    /// storage latency. Consumers cannot infer a shortened grant lifetime.
    ///
    /// # Errors
    ///
    /// Refuses a window extending beyond the calculation's lease.
    pub fn worker_start(
        &self,
        now: Instant,
        deadline: Instant,
    ) -> Result<Instant> {
        ensure!(
            now.checked_add(self.lifetime)
                .is_some_and(|end| end <= deadline),
            "GOL calculation expires before effect completion"
        );
        Ok(now)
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
            PermitIssue {
                id: Uuid::new_v4(),
                now,
            },
            |_| Ok((PermitPurpose::Worker(native_authorization), ())),
        )?;
        Ok(token)
    }

    pub(super) fn begin_reserved_native(
        &self,
        tenant: &str,
        calculation: &str,
        invalid: Arc<AtomicBool>,
        boundary: OwnedMutexGuard<()>,
        id: Uuid,
    ) -> Result<String> {
        let (token, ()) = self.begin_with(
            tenant,
            calculation,
            invalid,
            boundary,
            PermitIssue {
                id,
                now: Instant::now(),
            },
            |_| Ok((PermitPurpose::DurableNative, ())),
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
            PermitIssue {
                id: Uuid::new_v4(),
                now: window.now,
            },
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
        PermitIssue { id, now }: PermitIssue,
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
        let mut records = self
            .records
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        records.reap(now);
        ensure!(
            records.active.len() < self.capacity,
            "GOL effect capacity reached"
        );
        ensure!(!records.settled.contains_key(&id), "GOL effect unavailable");
        let (purpose, output) = prepare(id)?;
        if matches!(purpose, PermitPurpose::Worker(Some(_))) {
            // Reserve replay capacity before the native notification can run.
            let pending = records
                .active
                .values()
                .filter(|permit| {
                    matches!(permit.purpose, PermitPurpose::Worker(Some(_)))
                })
                .count();
            ensure!(
                records.settled.len() + pending < self.capacity,
                "GOL Native settlement capacity reached"
            );
        }
        let Entry::Vacant(slot) = records.active.entry(id) else {
            anyhow::bail!("GOL effect unavailable");
        };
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

    pub fn is_ordinary(&self, token: &str) -> Result<bool> {
        let Ok(id) = Uuid::parse_str(token) else {
            return Ok(false);
        };
        let records = self
            .records
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        Ok(records.active.get(&id).is_some_and(|permit| {
            !matches!(
                permit.purpose,
                PermitPurpose::Worker(Some(_)) | PermitPurpose::DurableNative
            )
        }))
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
        let mut records = self
            .records
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        if let Some(record) = records.settled.get(&id) {
            return Ok((succeeded &&
                record.live(now) &&
                record.tenant.as_ref() == tenant &&
                record.calculation.as_ref() == calculation)
                .then(|| CompletedPermit {
                    native_authorization: Some(record.authorization.clone()),
                }));
        }
        let Entry::Occupied(slot) = records.active.entry(id) else {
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
        if let Some(authorization) = outcome
            .as_ref()
            .and_then(|done| done.native_authorization.as_ref())
        {
            records.settled.insert(
                id,
                SettledNative {
                    tenant: permit.tenant.clone(),
                    calculation: permit.calculation.clone(),
                    invalid: Arc::clone(&permit.invalid),
                    expires: now
                        .checked_add(NATIVE_SETTLEMENT_REPLAY_WINDOW)
                        .unwrap_or(permit.expires),
                    authorization: authorization.clone(),
                },
            );
        }
        // Publish the immutable replay record before releasing the effect
        // gate.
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
        let mut records = self
            .records
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?;
        records.reap(now);
        let Some(permit) = records.active.get_mut(&id) else {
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
        self.records
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL effects unavailable"))?
            .reap(now);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pending_native_authorization_is_released_only_on_confirmed_completion()
    -> Result<()> {
        let now = Instant::now();
        for (succeeded, finished_at, expected) in [
            (true, now, Some("signed-baseline")),
            (false, now, None),
            (true, now + Duration::from_secs(31), None),
        ] {
            let permits = Permits::new(1, Duration::from_secs(30))?;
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
            assert_eq!(
                permits
                    .complete(
                        &permit,
                        "tenant",
                        "calculation",
                        true,
                        finished_at
                    )?
                    .and_then(|outcome| outcome.native_authorization)
                    .as_deref(),
                expected
            );
        }
        Ok(())
    }

    #[test]
    fn confirmed_native_receipt_replays_only_for_its_live_exact_owner()
    -> Result<()> {
        let lifetime = Duration::from_secs(30);
        let permits = Permits::new(1, lifetime)?;
        let now = Instant::now();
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
        let first = permits
            .complete(&permit, "tenant", "calculation", true, now)?
            .and_then(|outcome| outcome.native_authorization);
        assert_eq!(first.as_deref(), Some("signed-baseline"));
        assert!(gate.try_lock().is_ok());
        for (tenant, calculation, succeeded) in [
            ("other", "calculation", true),
            ("tenant", "other", true),
            ("tenant", "calculation", false),
        ] {
            assert!(
                permits
                    .complete(&permit, tenant, calculation, succeeded, now)?
                    .is_none()
            );
        }
        assert!(
            permits
                .complete(
                    &Uuid::new_v4().simple().to_string(),
                    "tenant",
                    "calculation",
                    true,
                    now
                )?
                .is_none()
        );
        let replay = permits
            .complete(&permit, "tenant", "calculation", true, now)?
            .and_then(|outcome| outcome.native_authorization);
        assert_eq!(replay, first);
        let after_http_timeout = now + Duration::from_secs(35);
        assert_eq!(
            permits
                .complete(
                    &permit,
                    "tenant",
                    "calculation",
                    true,
                    after_http_timeout
                )?
                .and_then(|outcome| outcome.native_authorization),
            first
        );
        assert!(
            permits
                .complete(
                    &permit,
                    "tenant",
                    "calculation",
                    true,
                    now + NATIVE_SETTLEMENT_REPLAY_WINDOW
                )?
                .is_none()
        );
        invalid.store(true, Ordering::Release);
        assert!(
            permits
                .complete(
                    &permit,
                    "tenant",
                    "calculation",
                    true,
                    after_http_timeout
                )?
                .is_none()
        );
        assert!(gate.try_lock().is_ok());
        Ok(())
    }

    #[test]
    fn confirmed_native_replays_do_not_consume_ordinary_permit_capacity()
    -> Result<()> {
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let now = Instant::now();
        let gate = Arc::new(tokio::sync::Mutex::new(()));
        let begin = |native: Option<String>, at| -> Result<_> {
            permits.begin(
                "tenant",
                "calculation",
                Arc::new(AtomicBool::new(false)),
                Arc::clone(&gate).try_lock_owned()?,
                at,
                native,
            )
        };
        let native = begin(Some("signed-baseline".into()), now)?;
        assert!(
            permits
                .complete(&native, "tenant", "calculation", true, now)?
                .is_some()
        );
        assert!(begin(Some("another-baseline".into()), now).is_err());
        let ordinary = begin(None, now)?;
        assert!(
            permits
                .complete(&ordinary, "tenant", "calculation", true, now)?
                .is_some()
        );
        assert!(
            permits
                .complete(&ordinary, "tenant", "calculation", true, now)?
                .is_none()
        );
        assert!(
            begin(
                Some("next-baseline".into()),
                now + NATIVE_SETTLEMENT_REPLAY_WINDOW
            )
            .is_ok()
        );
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
        assert!(
            permits
                .complete(&token, "tenant", "calculation", true, now)?
                .is_none()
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
