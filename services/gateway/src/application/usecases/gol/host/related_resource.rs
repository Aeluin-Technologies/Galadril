//! Bind a secondary resource to the exact admitted trigger before transfer.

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
    RelatedResourceRequest,
};
use super::{
    Dependency, DependencyAuthority, EffectBatch, GolService,
    MAX_DEPENDENCIES, Operation, Permission, RuntimeError, Worker,
    ingress_floor, verify_channel_key, worker_runtime_failure,
};
use crate::domain::upload::Session;

const MAX_TRIGGER_BYTES: usize = 8 * 1024 * 1024;
const MAX_ATTACHMENT_BYTES: usize = 12 * 1024 * 1024;

const RECEIVER_WINDOW_MS: i64 = 20_000;

pub(super) struct AttachmentSource {
    pub dependency: Dependency,
    pub mime: String,
    issuer: String,
    publication: Session,
}

#[derive(Deserialize)]
struct ResourceEnvelope {
    resource_links: ResourceLinks,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ResourceLinks {
    version: u8,
    primary_name: String,
    secondary: Vec<SecondaryResource>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SecondaryResource {
    name: String,
    media_type: String,
    key: String,
    sha256: String,
}

fn raw_identity<'a>(key: &'a str, tenant: &str) -> Result<(&'a str, &'a str)> {
    let (group, tail) = key
        .strip_prefix(&format!("{tenant}/raw/"))
        .and_then(|tail| tail.split_once('/'))
        .context(RuntimeError::Denied)?;
    let (nonce, name) = tail.split_once('/').context(RuntimeError::Denied)?;
    ensure!(
        (1..=64).contains(&group.len()) &&
            group.bytes().all(
                |b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-')
            ) &&
            nonce.len() == 32 &&
            nonce.bytes().all(|byte| byte.is_ascii_hexdigit()) &&
            (1..=255).contains(&name.len()) &&
            !name.starts_with('.') &&
            !name.ends_with('.') &&
            name.bytes().all(|b| b.is_ascii_alphanumeric() ||
                matches!(b, b'_' | b'-' | b'.')),
        RuntimeError::Denied
    );
    Ok((group, name))
}

fn attachment(
    trigger: &[u8],
    tenant: &str,
    primary_key: &str,
    requested: &RelatedResourceRequest,
) -> Result<SecondaryResource> {
    let ResourceEnvelope {
        resource_links: links,
    } = serde_json::from_slice(trigger).map_err(|_| RuntimeError::Denied)?;
    let (group, primary_name) = raw_identity(primary_key, tenant)?;
    ensure!(
        links.version == 1 &&
            links.primary_name == primary_name &&
            links.secondary.len() <= 32,
        RuntimeError::Denied
    );
    let mut names = std::collections::BTreeSet::from([primary_name]);
    for resource in &links.secondary {
        let (source_group, name) = raw_identity(&resource.key, tenant)?;
        ensure!(
            group == source_group &&
                name == resource.name &&
                names.insert(name),
            RuntimeError::Denied
        );
    }
    let selected = links
        .secondary
        .into_iter()
        .nth(requested.index)
        .context(RuntimeError::Denied)?;
    ensure!(
        selected.key == requested.source_key &&
            selected.sha256 == requested.sha256 &&
            (1..=128).contains(&selected.media_type.len()) &&
            selected.media_type.bytes().all(|b| b.is_ascii_graphic()),
        RuntimeError::Denied
    );
    Ok(selected)
}

fn check_ingress_origin(
    metadata: Option<&HashMap<String, String>>,
    tenant: &str,
    owner: &str,
    raw_key: &str,
    issuer: &str,
) -> Result<()> {
    let metadata = metadata.context(RuntimeError::Denied)?;
    let field = |key| metadata.get(key).map(String::as_str);
    ensure!(
        field("tenant") == Some(tenant) &&
            field("owner") == Some(owner) &&
            field("authz-origin") == Some("gateway") &&
            issuer.starts_with("service:") &&
            field("authz-issuer") == Some(issuer) &&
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
    pub(super) async fn admit_related_resource(
        &self,
        requested: &RelatedResourceRequest,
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

        let (group, _) = raw_identity(trigger_key, tenant)?;
        let binding = backend
            .profile
            .related_resource_bindings
            .get(&format!("{tenant}/{group}"))
            .context(RuntimeError::Denied)?;
        ensure!(binding.target == requested.symbol, RuntimeError::Denied);
        let issuer = &binding.issuer;
        let floor =
            ingress_floor(&backend.profile.ingress_floors, tenant, group)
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
                issuer,
            )?;
            let (primary, _) = self
                .verify_journal_source(
                    tenant,
                    trigger_key,
                    &worker.admission.input.revision,
                    trigger.metadata().context(RuntimeError::Denied)?,
                )
                .await?;
            let marker = trigger
                .metadata()
                .and_then(|fields| fields.get("authz-gol-admission"))
                .context(RuntimeError::Denied)?;
            ensure!(
                <[u8; 32]>::from(Sha256::digest(marker.as_bytes())) ==
                    worker.source_marker,
                RuntimeError::Denied
            );
            ensure!(
                trigger.e_tag() ==
                    Some(worker.admission.input.revision.as_ref()),
                RuntimeError::Denied
            );

            let expected = trigger
                .metadata()
                .and_then(|values| values.get("ingestion-sha256"))
                .cloned()
                .context(RuntimeError::Denied)?;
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
            ensure!(
                format!("{:x}", Sha256::digest(&content)) == expected,
                RuntimeError::Denied
            );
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
                        Some(&worker.current_facts()),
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
                issuer,
            )?;
            ensure!(
                object
                    .metadata()
                    .and_then(|values| values.get("ingestion-sha256")) ==
                    Some(&requested.sha256) &&
                    object.content_type() ==
                        Some(selected.media_type.as_str()),
                RuntimeError::Denied
            );
            let revision = object
                .e_tag()
                .filter(|value| !value.is_empty() && value.len() <= 1024)
                .context(RuntimeError::Denied)?
                .to_owned();

            let (secondary, _) = self
                .verify_journal_source(
                    tenant,
                    &requested.source_key,
                    &revision,
                    object.metadata().context(RuntimeError::Denied)?,
                )
                .await?;
            ensure!(
                primary.accepts_attachment(&secondary) &&
                    primary.route.pipeline_id == batch.lease.pipeline &&
                    primary.route.revision_id == batch.lease.revision &&
                    primary.issuer == *issuer,
                RuntimeError::Denied
            );
            Ok::<_, anyhow::Error>((revision, selected.media_type, primary))
        })
        .await
        .map_err(|_| RuntimeError::Unavailable)??;

        let (revision, mime, publication) = source;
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
                facts: &worker.current_facts(),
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
            issuer: issuer.clone(),
            publication,
        })
    }

    /// Verifies actual bytes only after both pinned and current transfer
    /// policy.
    pub(super) async fn verify_related_resource_bytes(
        &self,
        requested: &RelatedResourceRequest,
        actor: &super::Actor,
        source: &AttachmentSource,
    ) -> Result<()> {
        let backend = self.backend()?;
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
                &source.issuer,
            )?;
            ensure!(
                object.e_tag() == Some(source.dependency.revision.as_str()) &&
                    object
                        .metadata()
                        .and_then(|values| values.get("ingestion-sha256")) ==
                        Some(&requested.sha256) &&
                    object.content_type() == Some(source.mime.as_str()),
                RuntimeError::Denied
            );
            let (secondary, _) = self
                .verify_journal_source(
                    &actor.tenant,
                    &requested.source_key,
                    &source.dependency.revision,
                    object.metadata().context(RuntimeError::Denied)?,
                )
                .await?;
            ensure!(
                source.publication.accepts_attachment(&secondary),
                RuntimeError::Denied
            );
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
    ) -> Result<(), RuntimeError> {
        let verify = || -> Result<()> {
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
            ensure!(
                self.workers.permits.attachment_receiver(
                    id,
                    action,
                    Instant::now()
                )?,
                RuntimeError::Denied
            );
            Ok(())
        };
        verify().map_err(|error| worker_runtime_failure(&error))
    }

    pub(super) fn validate_attachment_receiver(
        &self,
        request: &BeginEffects,
    ) -> Result<()> {
        if let [effect] = request.effects.as_slice() &&
            let Some(attachment) = &effect.related_resource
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
        authorized: &AttachmentSource,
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
            .related_resource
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
        let claim = AttachmentClaim {
            tenant_id: request.tenant_id.clone(),
            source_key: requested.source_key.clone(),
            sha256: requested.sha256.clone(),
            mime: authorized.mime.clone(),
            request_id: receiver.request_id.clone(),
            deadline_ms: receiver.deadline_ms,
        };
        self.workers.permits.begin_attachment(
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
        )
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
    fn relation_requires_the_admitted_primary_and_committed_bytes()
    -> Result<()> {
        let primary =
            format!("tenant/raw/samples/{}/reading.json", "c".repeat(32));
        let attached =
            format!("tenant/raw/samples/{}/plot.pdf", "d".repeat(32));
        let digest = "f".repeat(64);
        let envelope = json!({"resource_links":{
            "version": 1, "primary_name": "reading.json",
            "secondary":[{
                "name": "plot.pdf", "media_type":"application/pdf",
                "key":attached, "sha256":digest,
            }]
        }});
        let mut request = RelatedResourceRequest {
            symbol: "samples.files::Report".to_owned(),
            index: 0,
            source_key: attached,
            sha256: digest,
            receiver: None,
        };
        let body = serde_json::to_vec(&envelope)?;
        assert_eq!(
            attachment(&body, "tenant", &primary, &request)?.media_type,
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

        for invalid in [
            body.clone().into_iter().take(3).collect(),
            serde_json::to_vec(
                &json!({"resource_links":{"version":2, "primary_name":"reading.json", "secondary":[]}}),
            )?,
            serde_json::to_vec(&json!({"metadata":{"attachments":[]}}))?,
        ] {
            assert!(
                attachment(&invalid, "tenant", &primary, &request).is_err()
            );
        }
        let mut legacy = envelope;
        let record = legacy
            .get_mut("resource_links")
            .and_then(|metadata| metadata.get_mut("secondary"))
            .and_then(serde_json::Value::as_array_mut)
            .and_then(|items| items.first_mut())
            .and_then(serde_json::Value::as_object_mut)
            .context("missing legacy fixture")?;
        record.remove("key");
        record.remove("sha256");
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
    fn only_the_configured_issuer_proves_source_origin() -> Result<()> {
        let key = "test/raw/samples/object";
        let mutable = [
            ("tenant", "test"),
            ("owner", "owner"),
            ("authz-origin", "gateway"),
            ("authz-issuer", "service:collector"),
            ("authz-permission", "ingest"),
            ("authz-resource", "raw:test/raw/samples/object"),
            ("authz-gol-admission", "internal"),
        ]
        .into_iter()
        .map(|(key, value)| (key.to_owned(), value.to_owned()))
        .collect();
        check_ingress_origin(
            Some(&mutable),
            "test",
            "owner",
            key,
            "service:collector",
        )?;
        assert!(
            check_ingress_origin(
                Some(&mutable),
                "other",
                "owner",
                key,
                "service:collector"
            )
            .is_err()
        );
        assert!(
            check_ingress_origin(
                Some(&mutable),
                "test",
                "resource",
                key,
                "service:collector"
            )
            .is_err()
        );
        assert!(
            check_ingress_origin(
                Some(&mutable),
                "test",
                "owner",
                "wrong",
                "service:collector"
            )
            .is_err()
        );
        let mut wrong = mutable;
        wrong.insert("authz-issuer".into(), "generic-upload".into());
        assert!(
            check_ingress_origin(
                Some(&wrong),
                "test",
                "owner",
                key,
                "service:collector"
            )
            .is_err()
        );
        Ok(())
    }
}
