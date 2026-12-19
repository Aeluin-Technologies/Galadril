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
    ) -> Result<String> {
        Ok("https://uploads.invalid".into())
    }

    async fn staging_revision(&self, _key: &str) -> Result<String> {
        self.heads.fetch_add(1, Ordering::SeqCst);
        Ok("\"trusted-etag\"".into())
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

    async fn issue_ingress(
        &self,
        tenant: &str,
        user: &str,
        source: &str,
        revision: &str,
        group: &str,
        context: &QueryContext,
    ) -> Result<String> {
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
    );
    let staging = format!("tenant_a/user_a/default/{}", "4".repeat(32));

    let result = service
        .complete_upload(
            "tenant_a",
            "user_a",
            "https://issuer.invalid",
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
    assert_eq!(
        failure.failure_kind.as_deref(),
        Some("authorization_dependency_failed")
    );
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
    );
    let nonce = "1".repeat(32);
    let staging = format!("tenant_a/user_a/default/{nonce}");
    let key = service
        .complete_upload(
            "tenant_a",
            "user_a",
            "https://issuer.invalid",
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
    );
    let staging = format!("tenant_a/user_a/default/{}", "2".repeat(32));
    assert!(
        service
            .complete_upload(
                "tenant_a",
                "user_a",
                "https://issuer.invalid",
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
                    "https://issuer.invalid",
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
