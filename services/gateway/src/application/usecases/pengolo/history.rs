//! Project authorized historical messages into model inputs and provenance.

use std::future::Future;

use anyhow::Context as _;
use serde::Deserialize;

use super::{
    EvidenceSource, PengoloService, Principal, Result, SendInput, Value,
    history_file_ids, string,
};

#[derive(Default)]
pub(super) struct History {
    pub(super) messages: Vec<Value>,
    pub(super) sources: Vec<EvidenceSource>,
}

trait HistoryAccess {
    fn evidence_visible(
        &mut self,
        evidence: &[EvidenceSource],
    ) -> impl Future<Output = Result<bool>> + Send;

    fn attachment(
        &mut self,
        id: &str,
    ) -> impl Future<Output = Result<(Value, EvidenceSource)>> + Send;
}

struct LiveHistoryAccess<'a> {
    service: &'a PengoloService,
    actor: &'a Principal<'a>,
    input: &'a SendInput,
}

impl HistoryAccess for LiveHistoryAccess<'_> {
    async fn evidence_visible(
        &mut self,
        evidence: &[EvidenceSource],
    ) -> Result<bool> {
        self.service
            .evidence_visible(self.actor, evidence, false)
            .await
    }

    async fn attachment(
        &mut self,
        id: &str,
    ) -> Result<(Value, EvidenceSource)> {
        let (file, source, _) =
            self.service.attachment(self.actor, self.input, id).await?;
        Ok((file, source))
    }
}

/// Move message ownership out of a workspace record.
///
/// # Errors
///
/// Rejects a record with an invalid workspace object.
pub(super) fn take_messages(data: &mut Value) -> Result<Vec<Value>> {
    let data = data.as_object_mut().context("Invalid conversation")?;
    Ok(match data.remove("messages") {
        Some(Value::Array(messages)) => messages,
        _ => Vec::new(),
    })
}

/// Decode provenance directly from a borrowed message.
///
/// # Errors
///
/// Rejects an invalid evidence declaration.
pub(super) fn message_evidence(
    message: &Value,
) -> Result<Vec<EvidenceSource>> {
    Ok(message
        .get("evidence")
        .map(Vec::deserialize)
        .transpose()?
        .unwrap_or_default())
}

/// Return model inputs and their exact provenance in one projection.
///
/// Attachment evidence is committed only if the whole message can be sent.
/// The caller supplies live authorization before any file is opened here.
///
/// # Errors
///
/// Returns invalid history metadata and evidence authorization errors.
pub(super) async fn prepare(
    service: &PengoloService,
    actor: &Principal<'_>,
    input: &SendInput,
    messages: Vec<Value>,
) -> Result<History> {
    collect(
        messages,
        LiveHistoryAccess {
            service,
            actor,
            input,
        },
    )
    .await
}

async fn collect(
    messages: Vec<Value>,
    mut access: impl HistoryAccess + Send,
) -> Result<History> {
    let mut history = History::default();
    let mut bytes = 0;
    'message: for mut message in messages.into_iter().rev() {
        if message.get("sourceUnavailable").and_then(Value::as_bool) ==
            Some(true)
        {
            continue;
        }
        let text_bytes = string(&message, "text")?.len();
        if bytes + text_bytes > 32768 || history.messages.len() >= 64 {
            break;
        }
        if message
            .get("status")
            .and_then(Value::as_str)
            .is_some_and(|status| status != "completed")
        {
            continue;
        }
        let evidence = message_evidence(&message)?;
        if !access.evidence_visible(&evidence).await? {
            continue;
        }

        let mut files = Vec::new();
        let mut attachment_sources = Vec::new();
        for id in history_file_ids(&message) {
            let Ok((file, source)) = access.attachment(id).await else {
                continue 'message;
            };
            files.push(file);
            attachment_sources.push(source);
        }

        let fields = message.as_object_mut().context("Invalid message")?;
        let content = fields.remove("text").context("Missing message text")?;
        let role = fields.remove("role").unwrap_or(Value::Null);
        history.sources.extend(attachment_sources);
        history.sources.extend(evidence);
        bytes += text_bytes;
        history.messages.push(Value::Object(
            [
                ("role".into(), role),
                ("content".into(), content),
                ("attachments".into(), Value::Array(files)),
            ]
            .into_iter()
            .collect(),
        ));
    }
    history.messages.reverse();
    Ok(history)
}

#[cfg(test)]
mod tests {
    use anyhow::ensure;
    use serde_json::json;

    use super::*;

    fn source(id: &str) -> EvidenceSource {
        EvidenceSource {
            resource_type: "pengolo_file".into(),
            resource_id: id.into(),
            manage: false,
            entity_id: None,
            modality: None,
            state_type: None,
        }
    }

    struct Fixture;

    impl HistoryAccess for Fixture {
        async fn evidence_visible(
            &mut self,
            evidence: &[EvidenceSource],
        ) -> Result<bool> {
            Ok(evidence
                .iter()
                .all(|source| source.resource_id != "revoked"))
        }

        async fn attachment(
            &mut self,
            id: &str,
        ) -> Result<(Value, EvidenceSource)> {
            ensure!(id != "unavailable", "Fixture attachment unavailable");
            Ok((json!({"file_id":id}), source(id)))
        }
    }

    #[tokio::test]
    async fn skipped_message_contributes_no_attachment_provenance()
    -> Result<()> {
        let messages = vec![
            json!({"role":"user","text":"old","fileIds":["old"]}),
            json!({"role":"user","text":"omitted","fileIds":["unused","unavailable"]}),
            json!({"role":"user","text":"new","fileIds":["new"]}),
        ];
        let history = collect(messages, Fixture).await?;
        assert_eq!(
            history.messages,
            [
                json!({"role":"user","content":"old","attachments":[{"file_id":"old"}]}),
                json!({"role":"user","content":"new","attachments":[{"file_id":"new"}]}),
            ]
        );
        let sources = history
            .sources
            .iter()
            .map(|source| source.resource_id.as_str())
            .collect::<Vec<_>>();
        assert_eq!(sources, ["new", "old"]);
        Ok(())
    }

    #[tokio::test]
    async fn replay_moves_the_latest_authorized_text_within_the_byte_budget()
    -> Result<()> {
        let newest = json!({"role":"assistant","text":"a".repeat(32768)});
        let expected = string(&newest, "text")?.as_ptr();
        let messages = vec![
            json!({"role":"user","text":"older"}),
            newest,
            json!({"role":"user","text":"revoked","evidence":[source("revoked")]}),
            json!({"role":"assistant","text":"failed","status":"failed"}),
        ];
        let history = collect(messages, Fixture).await?;
        assert!(history.sources.is_empty());
        assert_eq!(history.messages.len(), 1);
        let message = history.messages.first().context("missing message")?;
        assert_eq!(string(message, "content")?.as_ptr(), expected);
        Ok(())
    }

    #[tokio::test]
    async fn aborting_projection_drops_the_active_attachment_operation() {
        use std::sync::atomic::{AtomicBool, Ordering};
        use std::task::{Context, Waker};

        struct PendingAttachment<'a>(&'a AtomicBool);

        impl Drop for PendingAttachment<'_> {
            fn drop(&mut self) {
                self.0.store(true, Ordering::Relaxed);
            }
        }

        struct Pending<'a>(&'a AtomicBool);

        impl HistoryAccess for Pending<'_> {
            async fn evidence_visible(
                &mut self,
                _evidence: &[EvidenceSource],
            ) -> Result<bool> {
                Ok(true)
            }

            async fn attachment(
                &mut self,
                _id: &str,
            ) -> Result<(Value, EvidenceSource)> {
                let _attachment = PendingAttachment(self.0);
                std::future::pending().await
            }
        }

        let dropped = AtomicBool::new(false);
        let mut operation = Box::pin(collect(
            vec![json!({"role":"user","text":"open","fileIds":["file"]})],
            Pending(&dropped),
        ));
        let mut context = Context::from_waker(Waker::noop());
        assert!(operation.as_mut().poll(&mut context).is_pending());
        drop(operation);
        assert!(dropped.load(Ordering::Relaxed));
    }
}
