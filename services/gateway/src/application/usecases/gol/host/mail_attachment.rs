//! Bind a secondary mail source to the exact admitted trigger before transfer.

use std::collections::HashMap;
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use sha2::{Digest, Sha256};

use super::super::effect_scope::{AttachmentWindow, ReceiverAction};
use super::super::receipts::{
    AttachmentClaim, AttachmentGrant, valid_attachment_request_id,
};
use super::super::runtime::{
    AttachmentReceiverAction, AttachmentReceiverRequest, BeginEffects,
    MailAttachmentRequest,
};
use super::mail_attachment_delivery::{
    AttachmentReceiveOutcome, VerifiedAttachment,
};
use super::{
    Dependency, DependencyAuthority, EffectBatch, GolService,
    MAX_DEPENDENCIES, Operation, Permission, RuntimeError, Worker,
    ingress_floor, verify_channel_key, worker_runtime_failure,
};

const MAX_TRIGGER_BYTES: usize = 8 * 1024 * 1024;
const MAX_ATTACHMENT_BYTES: usize = 12 * 1024 * 1024;

const RECEIVER_WINDOW_MS: i64 = 20_000;

pub(super) struct AttachmentSource {
    pub dependency: Dependency,
    pub mime: String,
    pub verified: Option<VerifiedAttachment>,
}

#[derive(Deserialize)]
struct MessageEnvelope {
    metadata: MessageMetadata,
}

#[derive(Deserialize)]
struct MessageMetadata {
    source_kind: String,
    account_id: String,
    email_id: String,
    attachments: Vec<AttachmentMetadata>,
}

#[derive(Deserialize)]
struct AttachmentMetadata {
    source_name: String,
    content_type: String,
    source_key: Option<String>,
    source_sha256: Option<String>,
}

fn has_lower_hex(value: &str, size: usize) -> bool {
    value.len() == size &&
        value.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

fn checked_mail_key(key: &str, tenant: &str, expected_name: &str) -> bool {
    key.strip_prefix(&format!("{tenant}/raw/email/"))
        .and_then(|suffix| suffix.split_once('/'))
        .is_some_and(|(nonce, name)| {
            nonce.len() == 32 &&
                nonce.bytes().all(|byte| byte.is_ascii_hexdigit()) &&
                name == expected_name
        })
}

fn attachment(
    trigger: &[u8],
    tenant: &str,
    message_key: &str,
    requested: &MailAttachmentRequest,
) -> Result<AttachmentMetadata> {
    let envelope: MessageEnvelope =
        serde_json::from_slice(trigger).map_err(|_| RuntimeError::Denied)?;
    let MessageMetadata {
        source_kind,
        account_id,
        email_id,
        attachments,
    } = envelope.metadata;
    ensure!(
        source_kind == "email" &&
            has_lower_hex(&account_id, 32) &&
            has_lower_hex(&email_id, 32) &&
            attachments.len() <= 32,
        RuntimeError::Denied
    );
    let basename = format!("email-{account_id}-{email_id}");
    ensure!(
        checked_mail_key(message_key, tenant, &format!("{basename}.json")),
        RuntimeError::Denied
    );
    let selected = attachments
        .into_iter()
        .nth(requested.index)
        .context(RuntimeError::Denied)?;
    let expected_name = format!("{basename}-attachment-{}", requested.index);
    ensure!(
        selected.source_name == expected_name &&
            selected.source_key.as_deref() ==
                Some(requested.source_key.as_str()) &&
            selected.source_sha256.as_deref() ==
                Some(requested.sha256.as_str()) &&
            checked_mail_key(&requested.source_key, tenant, &expected_name),
        RuntimeError::Denied
    );
    Ok(selected)
}

fn check_ingress_origin(
    metadata: Option<&HashMap<String, String>>,
    tenant: &str,
    owner: &str,
    raw_key: &str,
) -> Result<()> {
    let metadata = metadata.context(RuntimeError::Denied)?;
    let field = |key| metadata.get(key).map(String::as_str);
    ensure!(
        field("tenant") == Some(tenant) &&
            field("owner") == Some(owner) &&
            field("authz-origin") == Some("gateway") &&
            field("authz-issuer") == Some("service:utils") &&
            field("authz-permission") == Some("ingest") &&
            field("authz-resource") ==
                Some(format!("raw:{raw_key}").as_str()) &&
            field("authz-gol-admission")
                .is_some_and(|token| !token.is_empty()),
        RuntimeError::Denied
    );
    Ok(())
}

impl GolService {
    pub(super) async fn admit_mail_attachment(
        &self,
        requested: &MailAttachmentRequest,
        batch: &mut EffectBatch<'_>,
    ) -> Result<AttachmentSource> {
        let backend = self.backend()?;
        let worker = batch.worker;
        ensure!(
            worker
                .resume
                .as_ref()
                .is_some_and(|scope| scope.exact_handoff),
            RuntimeError::Denied
        );
        let tenant = batch.actor.tenant.as_ref();
        let owner = batch.actor.subject_id.as_ref();
        let trigger_key = worker
            .admission
            .input
            .source_object_id
            .strip_prefix("raw:")
            .context(RuntimeError::Denied)?;

        let floor =
            ingress_floor(&backend.profile.ingress_floors, tenant, "email")
                .context(RuntimeError::Denied)?
                .join(&backend.profile.context_floor);
        let current = worker.admission.context.current_label()?;
        ensure!(
            batch.actor.clearance.admits(&current.join(&floor)),
            RuntimeError::Denied
        );

        let source = tokio::time::timeout(Duration::from_secs(8), async {
            let trigger = backend
                .client
                .get_object()
                .bucket(&backend.raw_bucket)
                .key(trigger_key)
                .if_match(worker.admission.input.revision.as_ref())
                .send()
                .await
                .map_err(|_| RuntimeError::Denied)?;
            check_ingress_origin(
                trigger.metadata(),
                tenant,
                owner,
                trigger_key,
            )?;
            ensure!(
                trigger.e_tag() ==
                    Some(worker.admission.input.revision.as_ref()),
                RuntimeError::Denied
            );

            let mut reader = trigger.body;
            let mut content = Vec::new();
            while let Some(chunk) = reader.next().await {
                let chunk = chunk.map_err(|_| RuntimeError::Unavailable)?;
                ensure!(
                    content.len().saturating_add(chunk.len()) <=
                        MAX_TRIGGER_BYTES,
                    RuntimeError::Denied
                );
                content.extend_from_slice(&chunk);
            }
            let selected =
                attachment(&content, tenant, trigger_key, requested)?;
            ensure!(
                self.auth
                    .is_authorized(
                        owner,
                        tenant,
                        Permission::View,
                        "raw",
                        &requested.source_key,
                        Some(&worker.facts),
                    )
                    .await?,
                RuntimeError::Denied
            );
            let object = backend
                .client
                .head_object()
                .bucket(&backend.raw_bucket)
                .key(&requested.source_key)
                .send()
                .await
                .map_err(|_| RuntimeError::Denied)?;
            check_ingress_origin(
                object.metadata(),
                tenant,
                owner,
                &requested.source_key,
            )?;
            ensure!(
                object.content_type() == Some(selected.content_type.as_str()),
                RuntimeError::Denied
            );
            let revision = object
                .e_tag()
                .filter(|value| !value.is_empty() && value.len() <= 1024)
                .context(RuntimeError::Denied)?
                .to_owned();

            Ok::<_, anyhow::Error>((revision, selected.content_type))
        })
        .await
        .map_err(|_| RuntimeError::Unavailable)??;

        let (revision, mime) = source;
        let dependency = Dependency {
            ontology: String::new(),
            target: String::new(),
            instance_id: format!("raw:{}", requested.source_key),
            revision,
            operation: Operation::Read,
        };
        worker.admission.context.include_input(&floor)?;

        let retained = {
            let mut history = worker
                .dependencies
                .lock()
                .map_err(|_| RuntimeError::Unavailable)?;
            ensure!(
                history.len() < MAX_DEPENDENCIES ||
                    history.contains(&dependency),
                RuntimeError::Denied
            );
            history.insert(dependency.clone());
            history.clone()
        };

        // Reauthorize retained inputs at the new label with the same fresh
        // actor that owns this effect boundary.
        self.recheck_dependency_set(
            DependencyAuthority {
                actor: batch.actor,
                calculation: &worker.admission.context,
                facts: &worker.facts,
            },
            &retained,
            &mut batch.archives,
            None,
        )
        .await?;
        batch.rechecked = retained;
        Ok(AttachmentSource {
            dependency,
            mime,
            verified: None,
        })
    }

    /// Verifies actual bytes only after both pinned and current transfer
    /// policy.
    pub(super) async fn verify_mail_attachment_bytes(
        &self,
        requested: &MailAttachmentRequest,
        actor: &super::Actor,
        source: &AttachmentSource,
    ) -> Result<VerifiedAttachment> {
        let backend = self.backend()?;
        let reservation = backend.attachment_transfers.reserve()?;
        tokio::time::timeout(Duration::from_secs(8), async {
            let object = backend
                .client
                .get_object()
                .bucket(&backend.raw_bucket)
                .key(&requested.source_key)
                .if_match(&source.dependency.revision)
                .send()
                .await
                .map_err(|_| RuntimeError::Denied)?;
            check_ingress_origin(
                object.metadata(),
                &actor.tenant,
                &actor.subject_id,
                &requested.source_key,
            )?;
            ensure!(
                object.e_tag() == Some(source.dependency.revision.as_str()) &&
                    object.content_type() == Some(source.mime.as_str()),
                RuntimeError::Denied
            );
            let length = object
                .content_length()
                .and_then(|length| usize::try_from(length).ok())
                .filter(|length| (1..=MAX_ATTACHMENT_BYTES).contains(length))
                .context(RuntimeError::Denied)?;
            let mut content = Vec::new();
            content
                .try_reserve_exact(length)
                .map_err(|_| RuntimeError::Unavailable)?;
            let mut reader = object.body;
            let mut digest = Sha256::new();
            while let Some(chunk) = reader.next().await {
                let chunk = chunk.map_err(|_| RuntimeError::Unavailable)?;
                ensure!(
                    content.len().saturating_add(chunk.len()) <= length,
                    RuntimeError::Denied
                );
                digest.update(&chunk);
                content.extend_from_slice(&chunk);
            }
            ensure!(
                content.len() == length &&
                    format!("{:x}", digest.finalize()) == requested.sha256,
                RuntimeError::Denied
            );
            Ok(VerifiedAttachment::new(content, reservation))
        })
        .await
        .map_err(|_| RuntimeError::Unavailable)?
    }

    /// This channel does not accept common worker or ingress credentials.
    pub(crate) fn verify_attachment_receiver_key(
        &self,
        encoded: &str,
    ) -> bool {
        self.backend
            .as_ref()
            .and_then(|backend| backend.attachment_receiver_key.as_ref())
            .is_some_and(|key| {
                verify_channel_key(
                    key,
                    encoded,
                    b"galadril.gol.scribe-attachment-receiver.v1",
                )
            })
    }

    /// Handles the authoritative receiver phase before it starts processing
    /// and after actual joined completion. The signed grant names the live
    /// permit.
    pub(crate) fn attachment_receiver(
        &self,
        request: AttachmentReceiverRequest,
    ) -> Result<AttachmentReceiveOutcome, RuntimeError> {
        let verify = || -> Result<AttachmentReceiveOutcome> {
            let backend = self.backend()?;
            ensure!(
                backend.attachment_receiver_key.is_some(),
                RuntimeError::Denied
            );
            let (action, grant, claim) = request.into_claim();
            ensure!(
                claim.deadline_ms > chrono::Utc::now().timestamp_millis(),
                RuntimeError::Denied
            );
            let id = backend
                .signer
                .as_ref()
                .context(RuntimeError::Denied)?
                .verify_attachment_grant(&grant, &claim)?;
            let action = match action {
                AttachmentReceiverAction::Consume => ReceiverAction::Consume,
                AttachmentReceiverAction::Finish => ReceiverAction::Finish,
            };
            backend.attachment_transfers.receive(
                &self.workers.permits,
                id,
                action,
            )
        };
        verify().map_err(|error| worker_runtime_failure(&error))
    }

    pub(super) fn validate_attachment_receiver(
        &self,
        request: &BeginEffects,
    ) -> Result<()> {
        if let [effect] = request.effects.as_slice() &&
            let Some(attachment) = &effect.mail_attachment
        {
            let backend = self.backend()?;
            ensure!(
                backend.attachment_receiver_key.is_some() &&
                    backend.signer.is_some(),
                RuntimeError::Denied
            );
            let receiver =
                attachment.receiver.as_ref().context(RuntimeError::Denied)?;
            ensure!(
                valid_attachment_request_id(&receiver.request_id),
                RuntimeError::Denied
            );
            attachment_deadline(receiver.deadline_ms)?;
        }
        Ok(())
    }

    pub(super) fn mint_attachment_effect(
        &self,
        request: &BeginEffects,
        worker: &Worker,
        authorized: AttachmentSource,
        boundary: tokio::sync::OwnedMutexGuard<()>,
    ) -> Result<(String, String)> {
        let backend = self.backend()?;
        ensure!(
            backend.attachment_receiver_key.is_some(),
            RuntimeError::Denied
        );
        let [effect] = request.effects.as_slice() else {
            anyhow::bail!(RuntimeError::Denied);
        };
        let requested = effect
            .mail_attachment
            .as_ref()
            .context(RuntimeError::Denied)?;
        let receiver =
            requested.receiver.as_ref().context(RuntimeError::Denied)?;
        let command = worker
            .resume
            .as_ref()
            .filter(|scope| scope.exact_handoff)
            .context(RuntimeError::Denied)?;
        ensure!(
            worker.admission.actor.tenant.as_ref() == request.tenant_id &&
                worker.admission.input.source_object_id.as_ref() ==
                    request.source_object_id &&
                command.pipeline == request.pipeline_id &&
                command.revision == request.pipeline_revision_id &&
                command.block == request.block_id &&
                authorized.dependency.instance_id.strip_prefix("raw:") ==
                    Some(requested.source_key.as_str()),
            RuntimeError::Denied
        );
        let signer = backend.signer.as_ref().context(RuntimeError::Denied)?;
        let window = attachment_deadline(receiver.deadline_ms)?;
        ensure!(window.deadline < worker.expires, RuntimeError::Denied);
        let verified = authorized.verified.context(RuntimeError::Denied)?;
        let deadline = window.deadline;
        let claim = AttachmentClaim {
            tenant_id: request.tenant_id.clone(),
            source_key: requested.source_key.clone(),
            sha256: requested.sha256.clone(),
            mime: authorized.mime,
            request_id: receiver.request_id.clone(),
            deadline_ms: receiver.deadline_ms,
        };
        let (permit, grant) = self.workers.permits.begin_attachment(
            &request.tenant_id,
            &request.context_id,
            Arc::clone(&worker.invalid),
            boundary,
            window,
            |id| {
                signer.issue_attachment_grant(&AttachmentGrant::new(
                    id,
                    command.command_id,
                    claim,
                ))
            },
        )?;
        let id = uuid::Uuid::parse_str(&permit)
            .context(RuntimeError::Unavailable)?;
        if let Err(error) =
            backend.attachment_transfers.store(id, verified, deadline)
        {
            let _resolved = self.workers.permits.complete(
                &permit,
                &request.tenant_id,
                &request.context_id,
                false,
                Instant::now(),
            )?;
            return Err(error);
        }
        Ok((permit, grant))
    }
}

fn attachment_deadline(deadline_ms: i64) -> Result<AttachmentWindow> {
    let now = Instant::now();
    let milliseconds =
        deadline_ms.saturating_sub(chrono::Utc::now().timestamp_millis());
    ensure!(
        (1..=RECEIVER_WINDOW_MS).contains(&milliseconds),
        RuntimeError::Denied
    );
    let deadline = now
        .checked_add(Duration::from_millis(u64::try_from(milliseconds)?))
        .context(RuntimeError::Denied)?;
    Ok(AttachmentWindow { now, deadline })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn exact_attachment_requires_the_admitted_message_and_committed_bytes()
    -> Result<()> {
        let account = "a".repeat(32);
        let mail = "b".repeat(32);
        let message = format!("email-{account}-{mail}");
        let primary =
            format!("tenant/raw/email/{}/{}.json", "c".repeat(32), message);
        let attached = format!(
            "tenant/raw/email/{}/{message}-attachment-0",
            "d".repeat(32)
        );
        let digest = "f".repeat(64);
        let envelope = json!({"metadata":{
            "source_kind":"email", "account_id":account, "email_id": mail,
            "attachments":[{
                "source_name": format!("{message}-attachment-0"), "content_type":"application/pdf",
                "source_key":attached, "source_sha256":digest,
            }]
        }});
        let mut request = MailAttachmentRequest {
            index: 0,
            source_key: attached,
            sha256: digest,
            receiver: None,
        };
        let body = serde_json::to_vec(&envelope)?;
        assert_eq!(
            attachment(&body, "tenant", &primary, &request)?.content_type,
            "application/pdf"
        );
        assert!(attachment(&body, "other", &primary, &request).is_err());
        assert!(
            attachment(
                &body,
                "tenant",
                &primary.replace(".json", ".txt"),
                &request
            )
            .is_err()
        );

        let mut legacy = envelope;
        let record = legacy
            .get_mut("metadata")
            .and_then(|metadata| metadata.get_mut("attachments"))
            .and_then(serde_json::Value::as_array_mut)
            .and_then(|items| items.first_mut())
            .and_then(serde_json::Value::as_object_mut)
            .context("missing legacy fixture")?;
        record.remove("source_key");
        record.remove("source_sha256");
        assert!(
            attachment(
                &serde_json::to_vec(&legacy)?,
                "tenant",
                &primary,
                &request
            )
            .is_err()
        );

        request.index = 1;
        assert!(attachment(&body, "tenant", &primary, &request).is_err());
        request.index = 0;
        request.sha256 = "0".repeat(64);
        assert!(attachment(&body, "tenant", &primary, &request).is_err());
        request.sha256 = "f".repeat(64);
        request.source_key =
            request.source_key.replace(&"d".repeat(32), &"c".repeat(32));
        assert!(attachment(&body, "tenant", &primary, &request).is_err());
        Ok(())
    }

    #[test]
    fn only_a_gateway_mail_bridge_finalization_proves_source_origin()
    -> Result<()> {
        let key = "test/raw/email/object";
        let mutable = [
            ("tenant", "test"),
            ("owner", "owner"),
            ("authz-origin", "gateway"),
            ("authz-issuer", "service:utils"),
            ("authz-permission", "ingest"),
            ("authz-resource", "raw:test/raw/email/object"),
            ("authz-gol-admission", "internal"),
        ]
        .into_iter()
        .map(|(key, value)| (key.to_owned(), value.to_owned()))
        .collect();
        check_ingress_origin(Some(&mutable), "test", "owner", key)?;
        assert!(
            check_ingress_origin(Some(&mutable), "other", "owner", key)
                .is_err()
        );
        assert!(
            check_ingress_origin(Some(&mutable), "test", "resource", key)
                .is_err()
        );
        assert!(
            check_ingress_origin(Some(&mutable), "test", "owner", "wrong")
                .is_err()
        );
        let mut wrong = mutable;
        wrong.insert("authz-issuer".into(), "generic-upload".into());
        assert!(
            check_ingress_origin(Some(&wrong), "test", "owner", key).is_err()
        );
        Ok(())
    }
}
