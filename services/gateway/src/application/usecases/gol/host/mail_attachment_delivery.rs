//! Bounded, single-delivery storage for the bytes Gateway already verified.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::io;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use anyhow::{Context, Result, ensure};
use axum::body::Bytes;
use futures::stream::{self, Stream};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use tokio::task::AbortHandle;
use uuid::Uuid;

use super::super::effect_scope::{Permits, ReceiverAction};
use super::RuntimeError;

// Four authoritative reads or HTTP responses can each own at most 12 MiB.
const BUFFER_SLOTS: usize = 4;
const FRAME_BYTES: usize = 64 * 1024;

pub(crate) enum AttachmentReceiveOutcome {
    Document(AttachmentDelivery),
    Finished,
}

/// The buffer reservation follows the bytes through delivery and cancellation.
pub(crate) struct AttachmentDelivery {
    bytes: Bytes,
    deadline: Instant,
    drained: Arc<AtomicBool>,
}

impl AttachmentDelivery {
    /// A finish claim becomes valid only after the response body reaches EOF.
    pub(crate) fn frames(self) -> impl Stream<Item = io::Result<Bytes>> {
        stream::unfold(Some(self), |pending| async move {
            let mut delivery = pending?;
            if Instant::now() >= delivery.deadline {
                return Some((
                    Err(io::Error::from(io::ErrorKind::TimedOut)),
                    None,
                ));
            }
            if delivery.bytes.is_empty() {
                delivery.drained.store(true, Ordering::Release);
                return None;
            }
            let len = FRAME_BYTES.min(delivery.bytes.len());
            let frame = delivery.bytes.split_to(len);
            Some((Ok(frame), Some(delivery)))
        })
    }
}

pub(super) struct VerifiedAttachment {
    content: Vec<u8>,
    _reservation: OwnedSemaphorePermit,
}

impl VerifiedAttachment {
    pub(super) fn new(
        content: Vec<u8>,
        reservation: OwnedSemaphorePermit,
    ) -> Self {
        Self {
            content,
            _reservation: reservation,
        }
    }
}

impl AsRef<[u8]> for VerifiedAttachment {
    fn as_ref(&self) -> &[u8] {
        &self.content
    }
}

struct StoredAttachment {
    bytes: Option<Bytes>,
    deadline: Instant,
    drained: Arc<AtomicBool>,
    cleanup: AbortHandle,
}

impl Drop for StoredAttachment {
    fn drop(&mut self) {
        self.cleanup.abort();
    }
}

pub(crate) struct AttachmentTransfers {
    slots: Arc<Semaphore>,
    entries: Arc<Mutex<HashMap<Uuid, StoredAttachment>>>,
}

impl AttachmentTransfers {
    pub(crate) fn new() -> Self {
        Self {
            slots: Arc::new(Semaphore::new(BUFFER_SLOTS)),
            entries: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    pub(super) fn reserve(&self) -> Result<OwnedSemaphorePermit> {
        Arc::clone(&self.slots)
            .try_acquire_owned()
            .map_err(|_| RuntimeError::Unavailable.into())
    }

    pub(super) fn store(
        &self,
        id: Uuid,
        attachment: VerifiedAttachment,
        deadline: Instant,
    ) -> Result<()> {
        let runtime = tokio::runtime::Handle::try_current()
            .context(RuntimeError::Unavailable)?;
        let mut entries =
            self.entries.lock().map_err(|_| RuntimeError::Unavailable)?;
        let Entry::Vacant(slot) = entries.entry(id) else {
            anyhow::bail!(RuntimeError::Denied);
        };
        let entries = Arc::downgrade(&self.entries);
        let cleanup = runtime
            .spawn(async move {
                tokio::time::sleep_until(deadline.into()).await;
                if let Some(entries) = entries.upgrade() &&
                    let Ok(mut entries) = entries.lock()
                {
                    entries.remove(&id);
                }
            })
            .abort_handle();
        slot.insert(StoredAttachment {
            bytes: Some(Bytes::from_owner(attachment)),
            deadline,
            drained: Arc::new(AtomicBool::new(false)),
            cleanup,
        });
        Ok(())
    }

    pub(super) fn receive(
        &self,
        permits: &Permits,
        id: Uuid,
        action: ReceiverAction,
    ) -> Result<AttachmentReceiveOutcome> {
        let mut entries =
            self.entries.lock().map_err(|_| RuntimeError::Unavailable)?;
        let Entry::Occupied(mut entry) = entries.entry(id) else {
            anyhow::bail!(RuntimeError::Denied);
        };
        let record = entry.get_mut();
        let now = Instant::now();
        ensure!(now < record.deadline, RuntimeError::Denied);
        match action {
            ReceiverAction::Consume => {
                ensure!(record.bytes.is_some(), RuntimeError::Denied);
                ensure!(
                    permits.attachment_receiver(id, action, now)?,
                    RuntimeError::Denied
                );
                Ok(AttachmentReceiveOutcome::Document(AttachmentDelivery {
                    bytes: record
                        .bytes
                        .take()
                        .context(RuntimeError::Denied)?,
                    deadline: record.deadline,
                    drained: Arc::clone(&record.drained),
                }))
            },
            ReceiverAction::Finish => {
                ensure!(
                    record.drained.load(Ordering::Acquire),
                    RuntimeError::Denied
                );
                ensure!(
                    permits.attachment_receiver(id, action, now)?,
                    RuntimeError::Denied
                );
                entry.remove();
                Ok(AttachmentReceiveOutcome::Finished)
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use futures::StreamExt;

    use super::super::super::effect_scope::AttachmentWindow;
    use super::*;

    #[tokio::test]
    async fn a_partial_body_keeps_its_memory_and_cannot_acknowledge_completion()
    -> Result<()> {
        let transfers = AttachmentTransfers::new();
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let gate = Arc::new(tokio::sync::Mutex::new(()));
        let invalid = Arc::new(AtomicBool::new(false));
        let now = Instant::now();
        let deadline = now + Duration::from_secs(20);
        let (token, _) = permits.begin_attachment(
            "tenant",
            "calculation",
            invalid,
            Arc::clone(&gate).try_lock_owned()?,
            AttachmentWindow { now, deadline },
            |id| Ok(id.simple().to_string()),
        )?;
        let id = Uuid::parse_str(&token)?;
        let other_reads = (1..BUFFER_SLOTS)
            .map(|_| transfers.reserve())
            .collect::<Result<Vec<_>>>()?;
        transfers.store(
            id,
            VerifiedAttachment::new(
                vec![42; FRAME_BYTES + 1],
                transfers.reserve()?,
            ),
            deadline,
        )?;
        let AttachmentReceiveOutcome::Document(delivery) =
            transfers.receive(&permits, id, ReceiverAction::Consume)?
        else {
            anyhow::bail!("Missing authorized attachment stream");
        };
        let mut frames = Box::pin(delivery.frames());
        let first = frames
            .next()
            .await
            .context("Missing first attachment frame")??;
        assert_eq!(first.len(), FRAME_BYTES);
        assert!(transfers.reserve().is_err());
        drop(frames);
        assert!(transfers.reserve().is_err());
        drop(first);
        assert!(transfers.reserve().is_ok());
        assert!(
            transfers
                .receive(&permits, id, ReceiverAction::Finish)
                .is_err()
        );
        assert!(
            permits
                .complete(
                    &token,
                    "tenant",
                    "calculation",
                    false,
                    Instant::now()
                )?
                .is_none()
        );
        assert!(gate.try_lock().is_err());
        drop(other_reads);
        Ok(())
    }

    #[tokio::test]
    async fn an_expired_stream_cannot_yield_another_frame_or_finish()
    -> Result<()> {
        let delivered = Arc::new(AtomicBool::new(false));
        let delivery = AttachmentDelivery {
            bytes: Bytes::from_static(b"attachment"),
            drained: Arc::clone(&delivered),
            deadline: Instant::now(),
        };
        let mut frames = Box::pin(delivery.frames());
        let result = frames.next().await.context("Missing expiry frame")?;
        assert!(
            matches!(result, Err(error) if error.kind() == io::ErrorKind::TimedOut)
        );
        assert!(frames.next().await.is_none());
        assert!(!delivered.load(Ordering::Acquire));
        Ok(())
    }
}
