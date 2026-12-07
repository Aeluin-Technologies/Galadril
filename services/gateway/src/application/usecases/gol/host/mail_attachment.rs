//! Bind a secondary mail source to the exact admitted trigger before transfer.

use std::collections::HashMap;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use sha2::{Digest, Sha256};

use super::super::runtime::MailAttachmentRequest;
use super::{
    Dependency, DependencyAuthority, EffectBatch, GolService,
    MAX_DEPENDENCIES, Operation, Permission, RuntimeError, ingress_floor,
};

const MAX_TRIGGER_BYTES: usize = 8 * 1024 * 1024;
const MAX_ATTACHMENT_BYTES: usize = 12 * 1024 * 1024;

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
    ) -> Result<Dependency> {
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

        let revision = tokio::time::timeout(Duration::from_secs(8), async {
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

            Ok::<_, anyhow::Error>(revision)
        })
        .await
        .map_err(|_| RuntimeError::Unavailable)??;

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
        Ok(dependency)
    }

    /// Verifies actual bytes only after both pinned and current transfer
    /// policy.
    pub(super) async fn verify_mail_attachment_bytes(
        &self,
        requested: &MailAttachmentRequest,
        actor: &super::Actor,
        revision: &str,
    ) -> Result<()> {
        let backend = self.backend()?;
        tokio::time::timeout(Duration::from_secs(8), async {
            let object = backend
                .client
                .get_object()
                .bucket(&backend.raw_bucket)
                .key(&requested.source_key)
                .if_match(revision)
                .send()
                .await
                .map_err(|_| RuntimeError::Denied)?;
            check_ingress_origin(
                object.metadata(),
                &actor.tenant,
                &actor.subject_id,
                &requested.source_key,
            )?;
            ensure!(object.e_tag() == Some(revision), RuntimeError::Denied);
            let mut reader = object.body;
            let mut digest = Sha256::new();
            let mut length: usize = 0;
            while let Some(chunk) = reader.next().await {
                let chunk = chunk.map_err(|_| RuntimeError::Unavailable)?;
                length = length.saturating_add(chunk.len());
                ensure!(length <= MAX_ATTACHMENT_BYTES, RuntimeError::Denied);
                digest.update(chunk);
            }
            ensure!(
                length > 0 &&
                    format!("{:x}", digest.finalize()) == requested.sha256,
                RuntimeError::Denied
            );

            Ok(())
        })
        .await
        .map_err(|_| RuntimeError::Unavailable)?
    }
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
