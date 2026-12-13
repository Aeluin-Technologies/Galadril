use std::sync::{Arc, Mutex};

use anyhow::{Result, anyhow, ensure};
use uuid::Uuid;

use super::*;
use crate::application::ports::audit_store::AuditOutcome;
use crate::application::ports::capability_activation::{
    CapabilityActivation, CapabilityActivationState,
};
use crate::application::ports::user_directory::{UserDirectory, UserStatus};
use crate::application::test_support::{
    AuthorizationDecision, TestAuditStore, TestAuthorization, audit,
};
use crate::application::usecases::iam_admin::tests::MemoryIamStore;
use crate::application::usecases::identity::IdentityService;

const ID: &str = "signalprobe.algorithm.count";
const VERSION: &str = "7.2.1+build";
const FIRST_REVISION: &str = "a41e1633-2b46-42cd-9aef-2a54e68f606a";

struct ScopedDirectory;

#[async_trait::async_trait]
impl UserDirectory for ScopedDirectory {
    async fn get_user_status(
        &self,
        tenant_id: &str,
        user_id: &str,
    ) -> Result<UserStatus> {
        Ok(if (tenant_id, user_id) == ("tenant-a", "actor") {
            UserStatus::Active
        } else {
            UserStatus::NotFound
        })
    }
}

#[derive(Default)]
struct FixtureRegistry {
    revision: Mutex<Option<Uuid>>,
}

#[async_trait::async_trait]
impl CapabilityActivation for FixtureRegistry {
    async fn set_activation(
        &self,
        tenant_id: &str,
        actor_id: &str,
        request: CapabilityActivationRequest<'_>,
    ) -> Result<CapabilityActivationReceipt, CapabilityActivationError> {
        assert_eq!((tenant_id, actor_id), ("tenant-a", "actor"));
        if (request.capability_id(), request.capability_version()) !=
            (ID, VERSION)
        {
            return Err(CapabilityActivationError::InvalidSelection);
        }
        let mut current = self
            .revision
            .lock()
            .map_err(|_| CapabilityActivationError::Unavailable)?;
        if *current != request.expected_activation_revision() {
            return Err(CapabilityActivationError::Conflict);
        }
        let next = match request.state() {
            CapabilityActivationState::Active => {
                Uuid::parse_str(FIRST_REVISION)
                    .map_err(|_| CapabilityActivationError::Unavailable)?
            },
            CapabilityActivationState::Revoked => Uuid::new_v4(),
        };
        *current = Some(next);
        Ok(CapabilityActivationReceipt {
            activation_revision: next,
        })
    }
}

fn service(
    decision: AuthorizationDecision,
    registry: Arc<FixtureRegistry>,
) -> (IamAdminService, Arc<TestAuditStore>) {
    let (audit, evidence) = audit();
    let service = IamAdminService::new(
        Arc::new(MemoryIamStore::default()),
        Arc::new(IdentityService::new(Arc::new(ScopedDirectory))),
        TestAuthorization::new(decision),
        audit,
    )
    .with_capability_activation(registry);
    (service, evidence)
}

#[tokio::test]
async fn plugin_activation_preserves_tenant_authority_and_exact_cas()
-> Result<()> {
    let registry = Arc::new(FixtureRegistry::default());
    let (service, evidence) =
        service(AuthorizationDecision::Allow, Arc::clone(&registry));
    let context = QueryContext::default();
    let activate = CapabilityActivationRequest::new(
        ID,
        VERSION,
        CapabilityActivationState::Active,
        None,
    )?;

    let activated = service
        .set_executable_capability_activation(
            "tenant-a", "actor", &context, activate,
        )
        .await?;
    assert_eq!(activated.activation_revision.to_string(), FIRST_REVISION);
    let stale = service
        .set_executable_capability_activation(
            "tenant-a", "actor", &context, activate,
        )
        .await
        .err()
        .and_then(|error| error.downcast::<CapabilityActivationError>().ok());
    assert_eq!(stale, Some(CapabilityActivationError::Conflict));

    let revoke = CapabilityActivationRequest::new(
        ID,
        VERSION,
        CapabilityActivationState::Revoked,
        Some(FIRST_REVISION),
    )?;
    let revoked = service
        .set_executable_capability_activation(
            "tenant-a", "actor", &context, revoke,
        )
        .await?;
    assert_ne!(revoked.activation_revision, activated.activation_revision);

    let events = evidence
        .events
        .lock()
        .map_err(|_| anyhow!("audit fixture poisoned"))?;
    assert_eq!(
        events.iter().map(|event| event.outcome).collect::<Vec<_>>(),
        [
            AuditOutcome::Attempted,
            AuditOutcome::Succeeded,
            AuditOutcome::Attempted,
            AuditOutcome::Failed,
            AuditOutcome::Attempted,
            AuditOutcome::Succeeded,
        ]
    );
    ensure!(events.iter().all(|event| event.resource_id ==
        format!("{ID}/{VERSION}") &&
        event.action == "set_executable_capability_activation" &&
        event.actor_id == "actor" &&
        event.tenant_id == "tenant-a"));
    assert_eq!(
        events
            .get(3)
            .and_then(|event| event.failure_kind.as_deref()),
        Some("activation_conflict")
    );
    Ok(())
}

#[tokio::test]
async fn plugin_activation_denies_foreign_service_and_nonadministrators_before_registry()
-> Result<()> {
    let registry = Arc::new(FixtureRegistry::default());
    let context = QueryContext::default();
    let request = CapabilityActivationRequest::new(
        ID,
        VERSION,
        CapabilityActivationState::Active,
        None,
    )?;
    for (tenant, actor, decision) in [
        ("tenant-b", "actor", AuthorizationDecision::Allow),
        ("tenant-a", "service:plugin", AuthorizationDecision::Allow),
        ("tenant-a", "actor", AuthorizationDecision::Deny),
        ("tenant-a", "actor", AuthorizationDecision::Fail),
    ] {
        let (service, evidence) = service(decision, Arc::clone(&registry));
        assert!(
            service
                .set_executable_capability_activation(
                    tenant, actor, &context, request
                )
                .await
                .is_err()
        );
        let events = evidence
            .events
            .lock()
            .map_err(|_| anyhow!("audit fixture poisoned"))?;
        assert_eq!(events.len(), 2);
        let last = events
            .last()
            .ok_or_else(|| anyhow!("expected a terminal audit outcome"))?;
        assert_eq!(
            last.outcome,
            if decision == AuthorizationDecision::Fail {
                AuditOutcome::Failed
            } else {
                AuditOutcome::Denied
            }
        );
    }
    assert!(
        registry
            .revision
            .lock()
            .map_err(|_| anyhow!("registry fixture poisoned"))?
            .is_none()
    );
    Ok(())
}

#[test]
fn plugin_activation_rejects_malformed_public_selector() {
    for (id, version, revision) in [
        ("other/tenant", VERSION, None),
        (ID, "7.2.1/foreign", None),
        (ID, VERSION, Some("A41E1633-2B46-42CD-9AEF-2A54E68F606A")),
        (ID, VERSION, Some("a41e1633-2b46-12cd-9aef-2a54e68f606a")),
    ] {
        assert!(matches!(
            CapabilityActivationRequest::new(
                id,
                version,
                CapabilityActivationState::Active,
                revision
            ),
            Err(CapabilityActivationError::InvalidSelection)
        ));
    }
}
