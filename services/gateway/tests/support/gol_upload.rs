//! Raw promotion must carry a trusted, version-pinned GOL admission.

use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use super::*;
use crate::application::ports::audit_store::AuditOutcome;
use crate::application::ports::upload_store::UploadAdmission;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, audit, identity,
};

#[derive(Default)]
struct Storage {
    heads: AtomicUsize,
    copies: Mutex<Vec<(String, String, String)>>,
}

#[async_trait::async_trait]
impl UploadStore for Storage {
    async fn stage_control(&self, _: &str, _: String) -> Result<()> {
        bail!("Unexpected inline control")
    }

    async fn presign_upload(
        &self,
        _key: &str,
        _expires: Duration,
        _: &crate::domain::upload::Declaration,
        _: crate::application::ports::upload_store::UploadAudience,
    ) -> Result<(String, std::collections::BTreeMap<String, String>)> {
        Ok((
            "https://uploads.invalid".into(),
            std::collections::BTreeMap::new(),
        ))
    }

    async fn staging_revision(&self, _key: &str) -> Result<String> {
        self.heads.fetch_add(1, Ordering::SeqCst);
        Ok("\"trusted-etag\"".into())
    }

    async fn promoted(
        &self,
        _: &crate::domain::upload::Session,
    ) -> Result<Option<String>> {
        Ok(Some("final".into()))
    }

    async fn inspect(&self, _: &crate::domain::upload::Session) -> Result<()> {
        Ok(())
    }

    async fn discard(&self, _: &str) -> Result<()> {
        Ok(())
    }

    async fn finalize_upload(
        &self,
        request: UploadFinalization<'_>,
    ) -> Result<String> {
        let mut copies = self
            .copies
            .lock()
            .map_err(|_| anyhow::anyhow!("test lock"))?;
        anyhow::ensure!(
            !copies
                .iter()
                .any(|(key, _, _)| key == request.destination_key),
            "immutable destination exists"
        );
        copies.push((
            request.destination_key.into(),
            request.staging_revision.into(),
            request.gol_admission.into(),
        ));
        Ok(request.destination_key.into())
    }
}

struct Admission {
    allow: bool,
    calls: AtomicUsize,
}
#[async_trait::async_trait]
impl UploadAdmission for Admission {
    fn validate_scenario_replay(&self, _: &str) -> Result<()> {
        bail!("Unexpected scenario admission")
    }

    async fn authorize_dispatch(
        &self,
        session: &Session,
        context: &QueryContext,
    ) -> Result<bool> {
        ensure!(!context.mfa_verified && !session.object_etag.is_empty());
        Ok(self.allow && session.route.symbol_key == "symbol")
    }

    async fn issue_ingress(
        &self,
        session: &crate::domain::upload::Session,
        context: &QueryContext,
    ) -> Result<String> {
        let tenant = session.tenant.as_str();
        let user = session.owner.as_str();
        let group = session.group.as_str();
        let source = session.object.as_str();
        let revision = session.staging_etag.as_str();
        self.calls.fetch_add(1, Ordering::SeqCst);
        anyhow::ensure!(self.allow, "ingress configuration unavailable");
        anyhow::ensure!(
            tenant == "tenant_a" && user == "user_a" && group == "default"
        );
        anyhow::ensure!(
            source.starts_with("tenant_a/raw/default/") &&
                source.ends_with("/file.txt")
        );
        anyhow::ensure!(
            revision == "\"trusted-etag\"" &&
                context.request_id == "trusted-request"
        );
        Ok("trusted-ingress-receipt".into())
    }
}

fn subject_context() -> QueryContext {
    QueryContext {
        request_id: "trusted-request".into(),
        ..QueryContext::default()
    }
}

#[tokio::test]
async fn authorization_provider_failure_prevents_promotion() -> Result<()> {
    let storage = Arc::new(Storage::default());
    let admission = Arc::new(Admission {
        allow: true,
        calls: AtomicUsize::new(0),
    });
    let auth = TestAuthorization::new(AuthorizationDecision::Fail);
    let (audit, events) = audit();
    let service = UploadService::new(
        std::sync::Arc::clone(&storage) as _,
        identity(true),
        auth,
        audit,
        std::sync::Arc::clone(&admission) as _,
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let staging = format!("tenant_a/user_a/default/{}", "4".repeat(32));

    let result = service
        .complete_upload(
            "tenant_a",
            "user_a",
            Origin::direct("https://issuer.invalid"),
            &subject_context(),
            UploadDestination {
                staging_key: &staging,
                target_name: "file.txt",
                group_id: None,
            },
        )
        .await;

    assert!(result.is_err());
    assert_eq!(storage.heads.load(Ordering::SeqCst), 0);
    assert_eq!(admission.calls.load(Ordering::SeqCst), 0);
    let events = events
        .events
        .lock()
        .map_err(|_| anyhow::anyhow!("test lock"))?;
    let [attempt, failure] = events.as_slice() else {
        anyhow::bail!("Expected an attempt and a terminal audit event.");
    };
    assert_eq!(attempt.outcome, AuditOutcome::Attempted);
    assert_eq!(failure.outcome, AuditOutcome::Failed);
    assert_eq!(attempt.resource_id, failure.resource_id);
    assert!(!attempt.resource_id.contains("file.txt"));
    assert!(!attempt.resource_id.contains("user_a"));
    assert_eq!(
        failure.failure_kind.as_deref(),
        Some("authorization_dependency_failed")
    );
    Ok(())
}

#[tokio::test]
async fn homonymous_tickets_keep_separate_opaque_audit_trails() -> Result<()> {
    let (audit, events) = audit();
    let service = UploadService::new(
        Arc::new(Storage::default()),
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Admission { allow: true, calls: AtomicUsize::new(0) }),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let context = subject_context();
    for _ in 0..2 {
        let ticket = service
            .request_staging_upload(
                "tenant_a",
                "user_a",
                &context,
                StageScope::direct(None, "issuer"),
                Declaration::fixture("private.txt"),
            )
            .await?;
        service
            .cancel(
                "tenant_a",
                "user_a",
                Origin::direct("issuer"),
                &context,
                &ticket.staging_key,
            )
            .await?;
    }
    let events = events
        .events
        .lock()
        .map_err(|_| anyhow::anyhow!("test lock"))?;
    let [first, _, _, _, second, _, _, _] = events.as_slice() else {
        anyhow::bail!("Expected two audited reservations and cancellations");
    };
    assert_ne!(first.resource_id, second.resource_id);
    for [attempt, terminal, cancel, cancelled] in events.as_chunks::<4>().0 {
        let reference = &attempt.resource_id;
        assert!(
            reference.bytes().all(|b| b.is_ascii_hexdigit()) &&
                reference.len() == 64
        );
        for event in [terminal, cancel, cancelled] {
            assert_eq!(&event.resource_id, reference);
        }
    }
    Ok(())
}

#[tokio::test]
async fn admission_binds_exact_bytes_and_immutable_name_before_promotion()
-> Result<()> {
    let storage = Arc::new(Storage::default());
    let admission = Arc::new(Admission {
        allow: true,
        calls: AtomicUsize::new(0),
    });
    let (audit, _) = audit();
    let service = UploadService::new(
        std::sync::Arc::clone(&storage) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        std::sync::Arc::clone(&admission) as _,
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let staging = service
        .request_staging_upload(
            "tenant_a",
            "user_a",
            &subject_context(),
            StageScope::direct(None, "https://issuer.invalid"),
            Declaration::fixture("file.txt"),
        )
        .await?
        .staging_key;
    let nonce = staging.rsplit('/').next().context("nonce")?;
    let key = service
        .complete_upload(
            "tenant_a",
            "user_a",
            Origin::direct("https://issuer.invalid"),
            &subject_context(),
            UploadDestination {
                staging_key: &staging,
                target_name: "file.txt",
                group_id: None,
            },
        )
        .await?;
    assert_eq!(key, format!("tenant_a/raw/default/{nonce}/file.txt"));
    assert_eq!(storage.heads.load(Ordering::SeqCst), 1);
    assert_eq!(admission.calls.load(Ordering::SeqCst), 1);
    let copies = storage
        .copies
        .lock()
        .map_err(|_| anyhow::anyhow!("test lock"))?;
    assert_eq!(
        copies.as_slice(),
        &[(
            key,
            "\"trusted-etag\"".into(),
            "trusted-ingress-receipt".into()
        )]
    );
    Ok(())
}

#[tokio::test]
async fn missing_ingress_authority_has_no_copy_or_relationship_effect()
-> Result<()> {
    let storage = Arc::new(Storage::default());
    let admission = Arc::new(Admission {
        allow: false,
        calls: AtomicUsize::new(0),
    });
    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    let (audit, _) = audit();
    let service = UploadService::new(
        std::sync::Arc::clone(&storage) as _,
        identity(true),
        std::sync::Arc::clone(&auth) as _,
        audit,
        std::sync::Arc::clone(&admission) as _,
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let staging = service
        .request_staging_upload(
            "tenant_a",
            "user_a",
            &subject_context(),
            StageScope::direct(None, "https://issuer.invalid"),
            Declaration::fixture("file.txt"),
        )
        .await?
        .staging_key;
    assert!(
        service
            .complete_upload(
                "tenant_a",
                "user_a",
                Origin::direct("https://issuer.invalid"),
                &subject_context(),
                UploadDestination {
                    staging_key: &staging,
                    target_name: "file.txt",
                    group_id: None
                }
            )
            .await
            .is_err()
    );
    assert_eq!(admission.calls.load(Ordering::SeqCst), 1);
    assert!(
        storage
            .copies
            .lock()
            .map_err(|_| anyhow::anyhow!("test lock"))?
            .is_empty()
    );
    assert!(
        auth.mutations
            .lock()
            .map_err(|_| anyhow::anyhow!("test lock"))?
            .is_empty()
    );
    Ok(())
}

#[tokio::test]
async fn invalid_staging_capability_cannot_mint_ingress_or_probe_storage()
-> Result<()> {
    let storage = Arc::new(Storage::default());
    let admission = Arc::new(Admission {
        allow: true,
        calls: AtomicUsize::new(0),
    });
    let (audit, _) = audit();
    let service = UploadService::new(
        std::sync::Arc::clone(&storage) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        std::sync::Arc::clone(&admission) as _,
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let nonce = "3".repeat(32);
    for staging in [
        format!("tenant_a/other/default/{nonce}"),
        format!("tenant_b/user_a/default/{nonce}"),
        format!("tenant_a/user_a/other/{nonce}"),
        format!("tenant_a/user_a/default/{nonce}/extra"),
        format!("tenant_a/user_a/default/{}", "z".repeat(32)),
    ] {
        assert!(
            service
                .complete_upload(
                    "tenant_a",
                    "user_a",
                    Origin::direct("https://issuer.invalid"),
                    &subject_context(),
                    UploadDestination {
                        staging_key: &staging,
                        target_name: "file.txt",
                        group_id: None
                    }
                )
                .await
                .is_err()
        );
    }
    assert_eq!(admission.calls.load(Ordering::SeqCst), 0);
    assert_eq!(storage.heads.load(Ordering::SeqCst), 0);
    assert!(
        storage
            .copies
            .lock()
            .map_err(|_| anyhow::anyhow!("test lock"))?
            .is_empty()
    );
    Ok(())
}

#[tokio::test]
async fn immutable_reservations_fail_closed_after_cancel_or_pin_substitution()
-> Result<()> {
    let storage = Arc::new(Storage::default());
    let service=UploadService::new(Arc::clone(&storage) as _,identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),audit().0,
        Arc::new(Admission{allow:true,calls:AtomicUsize::new(0)}),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let context = subject_context();
    let mut file = Declaration::fixture("file.txt");
    for capability in [("fixture.observe", "2"), ("unbound", "1")] {
        assert!(
            service
                .request_staging_upload(
                    "tenant_a",
                    "user_a",
                    &context,
                    StageScope {
                        group: None,
                        origin: Origin {
                            issuer: "issuer",
                            capability: Some(capability)
                        }
                    },
                    file.clone()
                )
                .await
                .is_err()
        );
    }
    let ticket = service
        .request_staging_upload(
            "tenant_a",
            "user_a",
            &context,
            StageScope::direct(None, "issuer"),
            file.clone(),
        )
        .await?;
    let replay = service
        .request_staging_upload(
            "tenant_a",
            "user_a",
            &context,
            StageScope::direct(None, "issuer"),
            file.clone(),
        )
        .await?;
    assert_eq!(ticket.staging_key, replay.staging_key);
    assert!(!service.reconcile_one().await?);
    assert!(
        service
            .request_staging_upload(
                "tenant_a",
                "user_a",
                &context,
                StageScope::direct(None, "foreign"),
                file.clone()
            )
            .await
            .is_err()
    );
    file.metadata.insert("source".into(), "new".into());
    assert!(
        service
            .request_staging_upload(
                "tenant_a",
                "user_a",
                &context,
                StageScope::direct(None, "issuer"),
                file
            )
            .await
            .is_err()
    );
    assert!(
        service
            .cancel(
                "tenant_a",
                "user_b",
                Origin::direct("issuer"),
                &context,
                &ticket.staging_key
            )
            .await
            .is_err()
    );
    for origin in [
        Origin::direct("other"),
        Origin {
            issuer: "issuer",
            capability: Some(("foreign", "1.0.0")),
        },
    ] {
        assert!(
            service
                .status(
                    "tenant_a",
                    "user_a",
                    origin,
                    &context,
                    &ticket.staging_key
                )
                .await
                .is_err()
        );
        assert!(
            service
                .cancel(
                    "tenant_a",
                    "user_a",
                    origin,
                    &context,
                    &ticket.staging_key
                )
                .await
                .is_err()
        );
    }
    let mut altered = context.clone();
    altered.internal_device = !altered.internal_device;
    assert!(
        service
            .cancel(
                "tenant_a",
                "user_a",
                Origin::direct("issuer"),
                &altered,
                &ticket.staging_key
            )
            .await
            .is_err()
    );
    service
        .cancel(
            "tenant_a",
            "user_a",
            Origin::direct("issuer"),
            &context,
            &ticket.staging_key,
        )
        .await?;
    let destination = UploadDestination {
        staging_key: &ticket.staging_key,
        target_name: "file.txt",
        group_id: None,
    };
    assert!(
        service
            .complete_upload(
                "tenant_a",
                "user_a",
                Origin::direct("issuer"),
                &context,
                destination
            )
            .await
            .is_err()
    );
    assert_eq!(storage.heads.load(Ordering::SeqCst), 0);
    Ok(())
}

#[tokio::test]
async fn only_matching_promoted_bytes_and_one_publisher_are_permitted()
-> Result<()> {
    let storage = Arc::new(Storage::default());
    let service=UploadService::new(Arc::clone(&storage) as _,identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),audit().0,
        Arc::new(Admission{allow:true,calls:AtomicUsize::new(0)}),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let context = subject_context();
    let file = Declaration::fixture("file.txt");
    let ticket = service
        .request_staging_upload(
            "tenant_a",
            "user_a",
            &context,
            StageScope::direct(None, "issuer"),
            file.clone(),
        )
        .await?;
    let destination = || UploadDestination {
        staging_key: &ticket.staging_key,
        target_name: "file.txt",
        group_id: None,
    };
    let object = service
        .complete_upload(
            "tenant_a",
            "user_a",
            Origin::direct("issuer"),
            &context,
            destination(),
        )
        .await?;
    assert_eq!(
        object,
        service
            .complete_upload(
                "tenant_a",
                "user_a",
                Origin::direct("issuer"),
                &context,
                destination()
            )
            .await?
    );
    assert_eq!(storage.copies.lock().ok().context("test lock")?.len(), 1);
    let s = service
        .owned(
            "tenant_a",
            "user_a",
            Origin::direct("issuer"),
            &ticket.staging_key,
        )
        .await?;
    let mut evidence = Evidence {
        tenant: s.tenant,
        owner: s.owner,
        issuer: "issuer".into(),
        viewers: Vec::new(),
        delegation_id: s.delegation,
        gol_admission: "trusted-ingress-receipt".into(),
        object_key: object,
        etag: "substitution".into(),
        size: file.size,
        media_type: file.mime.clone(),
        sha256: file.digest_hex()?,
        phase: Phase::Read,
        attempt_id: Uuid::new_v4().to_string(),
    };
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Refused
    ));
    evidence.etag = "final".into();
    evidence.issuer = "substitute".into();
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Refused
    ));
    evidence.issuer = "issuer".into();
    evidence.viewers.push("other".into());
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Refused
    ));
    evidence.viewers.clear();
    evidence.phase = Phase::Rejected;
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Refused
    ));
    evidence.phase = Phase::Publish;
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Refused
    ));
    evidence.phase = Phase::Read;
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Granted { tenant, route, token }
            if tenant == "tenant_a" && route.pipeline_id == "pipeline" &&
                !token.is_empty()
    ));
    evidence.phase = Phase::Publish;
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Granted { .. }
    ));
    let original = std::mem::replace(
        &mut evidence.attempt_id,
        Uuid::new_v4().to_string(),
    );
    assert!(matches!(service.permit(&evidence).await?, Decision::Retry));
    evidence.attempt_id = original;
    evidence.phase = Phase::Published;
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Granted { .. }
    ));
    assert!(matches!(
        service.permit(&evidence).await?,
        Decision::Refused
    ));
    Ok(())
}
