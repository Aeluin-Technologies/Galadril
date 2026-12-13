//! Receive a host-authorized document under its exact live transfer permit.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::io;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use anyhow::{Context, Result, ensure};
use axum::body::Bytes;
use futures::stream::{self, Stream};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use uuid::Uuid;

use super::super::effect_scope::{Permits, ReceiverAction};
use super::{
    GolService, RuntimeError, verify_channel_key, worker_runtime_failure,
};

const MAX_DOCUMENT_BYTES: usize = 12 * 1024 * 1024;
const MAX_DELIVERY_STREAMS: usize = 4;
const FRAME_BYTES: usize = 64 * 1024;

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum DocumentReceiverAction {
    Consume,
    Finish,
}

/// The receiver sees the opaque delivery grant and the public byte contract.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct DocumentReceiverRequest {
    action: DocumentReceiverAction,
    grant: String,
    mime: String,
    sha256: String,
    request_id: String,
    deadline_ms: i64,
}

#[derive(PartialEq, Eq)]
struct DocumentClaim {
    mime: String,
    sha256: String,
    request_id: String,
    deadline_ms: i64,
}

pub(crate) enum DocumentReceiveOutcome {
    Body(DocumentDelivery),
    Finished,
}

pub(crate) struct DocumentDelivery {
    bytes: Bytes,
    expires: Instant,
    drained: Arc<AtomicBool>,
}

impl DocumentDelivery {
    /// Terminal acknowledgement is available only after live transport EOF.
    pub(crate) fn frames(self) -> impl Stream<Item = io::Result<Bytes>> {
        stream::unfold(Some(self), |pending| async move {
            let mut delivery = pending?;
            if Instant::now() >= delivery.expires {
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

struct OwnedDocumentBytes {
    bytes: Bytes,
    _stream: OwnedSemaphorePermit,
}

impl AsRef<[u8]> for OwnedDocumentBytes {
    fn as_ref(&self) -> &[u8] {
        self.bytes.as_ref()
    }
}

// Only the future verified source/publication adapter may register an entry.
// A worker grant, input JSON or receiver credential cannot populate this map.
struct AuthorizedDocument {
    permit: Uuid,
    claim: DocumentClaim,
    bytes: Option<Bytes>,
    expires: Instant,
    drained: Arc<AtomicBool>,
}

pub(crate) struct DocumentTransfers {
    entries: Mutex<HashMap<Uuid, AuthorizedDocument>>,
    streams: Arc<Semaphore>,
}

impl DocumentTransfers {
    pub(crate) fn new() -> Self {
        Self {
            entries: Mutex::new(HashMap::new()),
            streams: Arc::new(Semaphore::new(MAX_DELIVERY_STREAMS)),
        }
    }

    fn receive(
        &self,
        permits: &Permits,
        grant: Uuid,
        action: ReceiverAction,
        claim: &DocumentClaim,
    ) -> Result<DocumentReceiveOutcome> {
        let mut entries =
            self.entries.lock().map_err(|_| RuntimeError::Unavailable)?;
        let now = Instant::now();
        entries.retain(|_, record| now < record.expires);
        let Entry::Occupied(mut entry) = entries.entry(grant) else {
            anyhow::bail!(RuntimeError::Denied);
        };
        let record = entry.get_mut();
        ensure!(record.claim == *claim, RuntimeError::Denied);
        match action {
            ReceiverAction::Consume => {
                let bytes =
                    record.bytes.as_ref().context(RuntimeError::Denied)?;
                ensure!(
                    (1..=MAX_DOCUMENT_BYTES).contains(&bytes.len()),
                    RuntimeError::Denied
                );
                let stream = Arc::clone(&self.streams)
                    .try_acquire_owned()
                    .map_err(|_| RuntimeError::Unavailable)?;
                ensure!(
                    format!("{:x}", Sha256::digest(bytes)) == claim.sha256,
                    RuntimeError::Denied
                );
                ensure!(Instant::now() < record.expires, RuntimeError::Denied);
                ensure!(
                    permits.attachment_receiver(
                        record.permit,
                        action,
                        Instant::now()
                    )?,
                    RuntimeError::Denied
                );
                let bytes =
                    record.bytes.take().context(RuntimeError::Denied)?;
                Ok(DocumentReceiveOutcome::Body(DocumentDelivery {
                    bytes: Bytes::from_owner(OwnedDocumentBytes {
                        bytes,
                        _stream: stream,
                    }),
                    expires: record.expires,
                    drained: Arc::clone(&record.drained),
                }))
            },
            ReceiverAction::Finish => {
                ensure!(
                    record.drained.load(Ordering::Acquire),
                    RuntimeError::Denied
                );
                ensure!(
                    permits.attachment_receiver(record.permit, action, now)?,
                    RuntimeError::Denied
                );
                entry.remove();
                Ok(DocumentReceiveOutcome::Finished)
            },
        }
    }
}

impl GolService {
    /// Only the dedicated document-receiver key authenticates this channel.
    pub(crate) fn verify_document_receiver_key(&self, encoded: &str) -> bool {
        self.backend
            .as_ref()
            .and_then(|backend| backend.document_receiver_key.as_ref())
            .is_some_and(|key| {
                verify_channel_key(
                    key,
                    encoded,
                    b"galadril.gol.scribe-document-receiver.v1",
                )
            })
    }

    /// Applies a one-use receiver transition under the exact prepared permit.
    pub(crate) fn document_receiver(
        &self,
        request: DocumentReceiverRequest,
    ) -> Result<DocumentReceiveOutcome, RuntimeError> {
        let receive = || -> Result<DocumentReceiveOutcome> {
            let backend = self.backend()?;
            ensure!(
                backend.document_receiver_key.is_some(),
                RuntimeError::Denied
            );
            let grant = uuid::Uuid::parse_str(&request.grant)
                .map_err(|_| RuntimeError::Denied)?;
            ensure!(
                !grant.is_nil() &&
                    grant.simple().to_string() == request.grant &&
                    chrono::Utc::now().timestamp_millis() <
                        request.deadline_ms,
                RuntimeError::Denied
            );
            let claim = DocumentClaim {
                mime: request.mime,
                sha256: request.sha256,
                request_id: request.request_id,
                deadline_ms: request.deadline_ms,
            };
            let action = match request.action {
                DocumentReceiverAction::Consume => ReceiverAction::Consume,
                DocumentReceiverAction::Finish => ReceiverAction::Finish,
            };
            backend.document_transfers.receive(
                &self.workers.permits,
                grant,
                action,
                &claim,
            )
        };
        receive().map_err(|error| worker_runtime_failure(&error))
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use futures::StreamExt;
    use serde_json::json;

    use super::super::super::effect_scope::AttachmentWindow;
    use super::*;

    fn authorized_document(
        transfers: &DocumentTransfers,
        permits: &Permits,
        gate: &Arc<tokio::sync::Mutex<()>>,
        bytes: Bytes,
    ) -> Result<(Uuid, DocumentClaim, String)> {
        let now = Instant::now();
        let expires = now + Duration::from_secs(20);
        let (token, _) = permits.begin_attachment(
            "tenant",
            "calculation",
            Arc::new(AtomicBool::new(false)),
            Arc::clone(gate).try_lock_owned()?,
            AttachmentWindow {
                now,
                deadline: expires,
            },
            |id| Ok(id.simple().to_string()),
        )?;
        let claim = DocumentClaim {
            mime: "text/plain".into(),
            sha256: format!("{:x}", Sha256::digest(&bytes)),
            request_id: Uuid::new_v4().simple().to_string(),
            deadline_ms: chrono::Utc::now().timestamp_millis() + 20_000,
        };
        let record = AuthorizedDocument {
            permit: Uuid::parse_str(&token)?,
            claim: DocumentClaim {
                mime: claim.mime.clone(),
                sha256: claim.sha256.clone(),
                request_id: claim.request_id.clone(),
                deadline_ms: claim.deadline_ms,
            },
            bytes: Some(bytes),
            expires,
            drained: Arc::new(AtomicBool::new(false)),
        };
        let grant = Uuid::new_v4();
        transfers
            .entries
            .lock()
            .map_err(|_| RuntimeError::Unavailable)?
            .insert(grant, record);
        Ok((grant, claim, token))
    }

    #[tokio::test]
    async fn only_an_opaque_exact_live_claim_can_deliver_once_and_finish_after_eof()
    -> Result<()> {
        let transfers = DocumentTransfers::new();
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let gate = Arc::new(tokio::sync::Mutex::new(()));
        let bytes = Bytes::from_static(b"verified document");
        let (grant, mut claim, token) =
            authorized_document(&transfers, &permits, &gate, bytes.clone())?;
        assert!(
            transfers
                .receive(
                    &permits,
                    Uuid::parse_str(&token)?,
                    ReceiverAction::Consume,
                    &claim
                )
                .is_err()
        );
        let expected = std::mem::replace(&mut claim.sha256, "0".repeat(64));
        assert!(
            transfers
                .receive(&permits, grant, ReceiverAction::Consume, &claim)
                .is_err()
        );
        claim.sha256 = expected;
        let DocumentReceiveOutcome::Body(delivery) = transfers.receive(
            &permits,
            grant,
            ReceiverAction::Consume,
            &claim,
        )?
        else {
            anyhow::bail!("Missing document body");
        };
        assert!(
            transfers
                .receive(&permits, grant, ReceiverAction::Consume, &claim)
                .is_err()
        );
        assert!(
            transfers
                .receive(&permits, grant, ReceiverAction::Finish, &claim)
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
        let actual = axum::body::to_bytes(
            axum::body::Body::from_stream(delivery.frames()),
            MAX_DOCUMENT_BYTES,
        )
        .await?;
        assert_eq!(actual, bytes);
        assert!(matches!(
            transfers.receive(
                &permits,
                grant,
                ReceiverAction::Finish,
                &claim
            )?,
            DocumentReceiveOutcome::Finished
        ));
        assert!(
            transfers
                .receive(&permits, grant, ReceiverAction::Finish, &claim)
                .is_err()
        );
        assert!(
            transfers
                .receive(&permits, grant, ReceiverAction::Consume, &claim)
                .is_err()
        );
        assert!(
            permits
                .complete(
                    &token,
                    "tenant",
                    "calculation",
                    true,
                    Instant::now()
                )?
                .is_some()
        );
        assert!(gate.try_lock().is_ok());
        Ok(())
    }

    #[tokio::test]
    async fn partial_response_retains_its_slot_and_never_completes()
    -> Result<()> {
        let transfers = DocumentTransfers::new();
        let permits = Permits::new(1, Duration::from_secs(30))?;
        let gate = Arc::new(tokio::sync::Mutex::new(()));
        let (grant, claim, _) = authorized_document(
            &transfers,
            &permits,
            &gate,
            Bytes::from(vec![42; FRAME_BYTES + 1]),
        )?;
        let other_streams = (1..MAX_DELIVERY_STREAMS)
            .map(|_| Arc::clone(&transfers.streams).try_acquire_owned())
            .collect::<Result<Vec<_>, _>>()?;
        let DocumentReceiveOutcome::Body(delivery) = transfers.receive(
            &permits,
            grant,
            ReceiverAction::Consume,
            &claim,
        )?
        else {
            anyhow::bail!("Missing document body");
        };
        let mut frames = Box::pin(delivery.frames());
        let frame =
            frames.next().await.context("Missing document frame")??;
        assert_eq!(frame.len(), FRAME_BYTES);
        assert_eq!(transfers.streams.available_permits(), 0);
        drop(frames);
        assert_eq!(transfers.streams.available_permits(), 0);
        drop(frame);
        assert_eq!(transfers.streams.available_permits(), 1);
        assert!(
            transfers
                .receive(&permits, grant, ReceiverAction::Finish, &claim)
                .is_err()
        );
        assert!(gate.try_lock().is_err());
        drop(other_streams);
        Ok(())
    }

    #[test]
    fn document_receiver_credential_is_independent_of_existing_keys()
    -> Result<()> {
        use super::super::super::{
            select_scribe_document_receiver_key, to_channel_key,
        };

        let worker = [1; 32];
        let signer = [2; 32];
        let issuer = to_channel_key(&[3; 32]);
        let other_receiver = to_channel_key(&[4; 32]);
        let select = |candidate| {
            select_scribe_document_receiver_key(
                &candidate,
                Some(&worker),
                Some(&signer),
                Some(&issuer),
                Some(&other_receiver),
            )
        };
        for existing in [worker, signer, [3; 32], [4; 32]] {
            assert!(select(existing).is_err());
        }
        let key = select([5; 32])?;
        let domain = b"galadril.gol.scribe-document-receiver.v1";
        assert!(verify_channel_key(&key, &"05".repeat(32), domain));
        assert!(!verify_channel_key(&key, &"04".repeat(32), domain));
        Ok(())
    }

    #[test]
    fn receiver_body_cannot_supply_a_tenant_or_storage_binding() -> Result<()>
    {
        let valid = json!({
            "action":"consume", "grant":Uuid::new_v4().simple().to_string(),
            "mime":"text/plain", "sha256":"f".repeat(64),
            "requestId":Uuid::new_v4().simple().to_string(), "deadlineMs":chrono::Utc::now().timestamp_millis(),
        });
        let _request: DocumentReceiverRequest =
            serde_json::from_value(valid.clone())?;
        for extra in ["tenantId", "sourceKey", "bytes"] {
            let mut wire = valid.clone();
            wire.as_object_mut()
                .context("missing receiver fields")?
                .insert(extra.to_owned(), json!("client-value"));
            assert!(
                serde_json::from_value::<DocumentReceiverRequest>(wire)
                    .is_err()
            );
        }
        Ok(())
    }
}
