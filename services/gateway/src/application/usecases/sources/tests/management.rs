//! Exercise admission, stale heads, audit and emergency revocation with all
//! worker profiles disabled.

use std::sync::atomic::{AtomicUsize, Ordering};

use super::*;
use crate::application::ports::audit_store::AuditOutcome;
use crate::application::ports::source_status::Lease;
use crate::application::test_support::{
    AuthorizationDecision, TestAuditStore, TestAuthorization, audit, identity,
};

#[derive(Default)]
struct Fixture {
    reads: AtomicUsize,
    writes: AtomicUsize,
    generation: AtomicUsize,
    stale_pin: bool,
}

pub(super) fn head() -> Sources {
    Sources {
        revision: "a".repeat(32),
        items: vec![Source {
            id: "inbox".into(),
            version: 3,
            owner: "owner".into(),
            state: SourceState::Active,
            spec: spec(),
        }],
    }
}

fn command() -> Command {
    Command {
        id: "inbox".into(),
        expected: head().revision,
        action: "revoke".into(),
        spec: None,
    }
}

#[async_trait::async_trait]
impl SourceRegistry for Fixture {
    async fn get(&self, tenant: &str) -> Result<Sources> {
        self.reads.fetch_add(1, Ordering::Relaxed);
        ensure!(tenant == "team", "Tenant mismatch");
        let mut sources = head();
        if self.stale_pin {
            let item = sources.items.first_mut().context("Missing fixture")?;
            item.state = SourceState::Suspended;
            item.spec.revision_id = "e".repeat(32);
        }
        Ok(sources)
    }

    async fn change(
        &self,
        tenant: &str,
        author: &str,
        expected: &str,
        change: SourceChange,
    ) -> Result<Sources> {
        self.writes.fetch_add(1, Ordering::Relaxed);
        let mut sources = head();
        ensure!(tenant == "team" && author == "admin", "Actor mismatch");
        ensure!(expected == sources.revision, "Revision mismatch");
        ensure!(change.action == SourceAction::Revoke, "Wrong command");
        let source = sources.items.first_mut().context("Missing fixture")?;
        ensure!(change.id == source.id, "Wrong source");
        source.version += 1;
        source.state = SourceState::Revoked;
        sources.revision = "b".repeat(32);
        Ok(sources)
    }
}

#[async_trait::async_trait]
impl SourceDestinations for Fixture {
    fn permits_classification(&self, _: &str, _: &SourceSpec) -> Result<bool> {
        Ok(true)
    }

    async fn destinations(
        &self,
        _: &str,
        _: &str,
        _: &QueryContext,
        _: &str,
        _: Option<&SourceSpec>,
    ) -> Result<Vec<Destination>> {
        bail!("GOL unavailable")
    }
}

#[async_trait::async_trait]
impl SourceStatusStore for Fixture {
    async fn reserve_nonce(&self, _: &str, _: &str, _: &str) -> Result<()> {
        bail!("Unexpected worker authentication")
    }

    async fn status(&self, tenant: &str, source: &Source) -> Result<String> {
        ensure!(tenant == "team" && source.owner == "owner", "Mismatch");
        self.generation
            .store(source.version.try_into()?, Ordering::Relaxed);
        Ok("ready".into())
    }

    async fn probe(&self, _: &str, _: &Source, _: u32) -> Result<()> {
        bail!("Unexpected probe")
    }

    async fn claim(
        &self,
        _: &str,
        _: &Source,
        _: &str,
        _: &str,
        _: u32,
    ) -> Result<Option<Lease>> {
        bail!("Unexpected claim")
    }

    async fn check(
        &self,
        _: &str,
        _: &Source,
        _: &str,
        _: &str,
        _: &str,
    ) -> Result<Lease> {
        bail!("Unexpected check")
    }

    async fn finish(
        &self,
        _: &str,
        _: &Source,
        _: &str,
        _: &str,
        _: &str,
        _: &str,
    ) -> Result<()> {
        bail!("Unexpected finish")
    }
}

fn service(
    fixture: &Arc<Fixture>,
    active: bool,
    auth: Arc<TestAuthorization>,
) -> (SourceService, Arc<TestAuditStore>) {
    let (audit, store) = audit();
    (
        SourceService {
            registry: Arc::<Fixture>::clone(fixture),
            gol: Arc::<Fixture>::clone(fixture),
            auth,
            identity: identity(active),
            policy: Arc::new(SourcePolicy::default()),
            status: Arc::<Fixture>::clone(fixture),
            audit,
        },
        store,
    )
}

impl SourceService {
    /// Resolve an existing, undisclosable source through real admission.
    pub(crate) fn for_graphql_test(decision: AuthorizationDecision) -> Self {
        let fixture = Arc::new(Fixture::default());
        service(&fixture, true, TestAuthorization::new(decision)).0
    }
}

#[tokio::test]
async fn acquisition_checks_both_permissions_before_registry_access()
-> Result<()> {
    for denied in [Some(Permission::Manage), Some(Permission::Ingest), None] {
        let fixture = Arc::new(Fixture::default());
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        if let Some(permission) = denied {
            auth.denied_permissions
                .lock()
                .map_err(|_| anyhow::anyhow!("Test authorizer unavailable"))?
                .push(permission);
        }
        let (sources, store) = service(&fixture, denied.is_some(), auth);
        let facts = background();
        assert!(sources.view("team", "admin", &facts).await.is_err());
        assert!(
            sources
                .change("team", "admin", &facts, command())
                .await
                .is_err()
        );
        assert_eq!(fixture.reads.load(Ordering::Relaxed), 0);
        assert_eq!(fixture.writes.load(Ordering::Relaxed), 0);
        let events =
            store.events.lock().map_err(|_| anyhow::anyhow!("Audit"))?;
        assert_eq!(events.len(), 2);
        assert_eq!(
            events.last().context("Missing audit")?.outcome,
            AuditOutcome::Denied
        );
    }
    Ok(())
}

#[tokio::test]
async fn acquisition_revocation_survives_lost_profile_and_fences_old_work()
-> Result<()> {
    let fixture = Arc::new(Fixture::default());
    let (sources, store) = service(
        &fixture,
        true,
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    let facts = background();
    let mut stale = command();
    stale.expected = "e".repeat(32);
    let result = sources.change("team", "admin", &facts, stale).await;
    assert!(matches!(result, Err(error)
        if error.downcast_ref::<Rejection>() == Some(&Rejection::Conflict)));
    assert_eq!(fixture.writes.load(Ordering::Relaxed), 0);

    let result = sources.change("team", "admin", &facts, command()).await?;
    assert_eq!(fixture.writes.load(Ordering::Relaxed), 1);
    assert_eq!(fixture.generation.load(Ordering::Relaxed), 4);
    let source = result.items.first().context("Missing result")?;
    assert_eq!(source.state, SourceState::Revoked);
    assert_eq!(source.status, "unavailable");
    assert!(source.spec.is_none());
    let events = store.events.lock().map_err(|_| anyhow::anyhow!("Audit"))?;
    let event = events.last().context("No audit")?;
    assert_eq!(event.outcome, AuditOutcome::Succeeded);
    assert_eq!(event.revision_id.as_deref(), Some(result.revision.as_str()));
    assert_ne!(event.resource_id, "inbox");
    assert_eq!(event.details, serde_json::json!({"operation":"revoke"}));
    Ok(())
}

#[tokio::test]
async fn acquisition_denies_stale_or_rebound_generations_before_policy()
-> Result<()> {
    let fixture = Arc::new(Fixture::default());
    let (sources, _) = service(
        &fixture,
        true,
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    let current = head().items.pop().context("Missing fixture")?;
    for change in [
        |source: &mut Source| source.owner = "admin".into(),
        |source: &mut Source| source.version += 1,
        |source: &mut Source| source.state = SourceState::Revoked,
        |source: &mut Source| source.spec.selection.push('x'),
        |source: &mut Source| source.spec.group.push('x'),
    ] {
        let mut candidate = current.clone();
        change(&mut candidate);
        let result = sources.authorize("team", &candidate).await;
        assert!(matches!(result, Err(error) if error.is::<StaleGeneration>()));
    }
    assert!(sources.authorize("other", &current).await.is_err());
    assert!(sources.authorize("team", &current).await.is_err());
    Ok(())
}

pub(super) fn profile() -> Result<SourcePolicy> {
    SourcePolicy::parse(&serde_json::to_vec(&serde_json::json!({
        "version": 1,
        "plugins": [],
        "connections": [{
            "tenant": "team",
            "worker": "north-a",
            "connector": "http",
            "id": "inbox",
            "selections": ["inbox"],
            "group": "default",
            "classification": "internal",
            "purpose": "review",
            "retention_days": 3,
            "max_bytes": 2048,
            "min_interval_seconds": 5
        }]
    }))?)
}

#[tokio::test]
async fn acquisition_catalog_keeps_other_tenants_profiles_private()
-> Result<()> {
    let fixture = Arc::new(Fixture::default());
    let (mut sources, _) = service(
        &fixture,
        true,
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    let mut policy = profile()?;
    policy.catalog.push(Connector {
        id: "private".into(),
        family: "plugin",
        ..Connector::default()
    });
    sources.policy = Arc::new(policy);
    for (tenant, expected) in [("team", 1), ("other", 0)] {
        let view = sources
            .project(tenant, "admin", &background(), head(), None)
            .await;
        assert!(view.destinations.is_empty());
        assert!(!view.catalog.iter().any(|c| c.connector.id == "private"));
        let http = view.catalog.iter().find(|c| c.connector.id == "http");
        assert_eq!(http.context("Missing HTTP")?.connections.len(), expected);
    }
    Ok(())
}

pub(super) struct OwnerDestinations;

#[async_trait::async_trait]
impl SourceDestinations for OwnerDestinations {
    fn permits_classification(
        &self,
        tenant: &str,
        spec: &SourceSpec,
    ) -> Result<bool> {
        Ok(tenant == "team" && spec.classification == "internal")
    }

    async fn destinations(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        group: &str,
        _: Option<&SourceSpec>,
    ) -> Result<Vec<Destination>> {
        ensure!(tenant == "team" && user == "owner", "Wrong principal");
        ensure!(group == "default", "Wrong destination");
        ensure!(!facts.mfa_verified && !facts.internal_device, "Stale MFA");
        Ok(vec![destination(&spec())])
    }
}

#[tokio::test]
async fn acquisition_rechecks_owner_ingest_permission_on_each_lease()
-> Result<()> {
    let fixture = Arc::new(Fixture::default());
    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    let (mut sources, _) = service(&fixture, true, Arc::clone(&auth));
    sources.policy = Arc::new(profile()?);
    sources.gol = Arc::new(OwnerDestinations);
    let current = head().items.pop().context("Missing fixture")?;
    let facts = sources.authorize("team", &current).await?;
    assert!(!facts.mfa_verified);
    auth.denied_permissions
        .lock()
        .map_err(|_| anyhow::anyhow!("Test authorizer unavailable"))?
        .push(Permission::Ingest);
    assert!(sources.authorize("team", &current).await.is_err());
    Ok(())
}

struct MissingPin;

#[async_trait::async_trait]
impl SourceDestinations for MissingPin {
    fn permits_classification(&self, _: &str, _: &SourceSpec) -> Result<bool> {
        Ok(true)
    }

    async fn destinations(
        &self,
        _: &str,
        _: &str,
        _: &QueryContext,
        _: &str,
        _: Option<&SourceSpec>,
    ) -> Result<Vec<Destination>> {
        Ok(Vec::new())
    }
}

#[tokio::test]
async fn acquisition_guard_distinguishes_denial_from_authority_outage()
-> Result<()> {
    let fixture = Arc::new(Fixture::default());
    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    let (mut sources, _) = service(&fixture, true, auth);
    sources.policy = Arc::new(profile()?);
    let mut current = head().items.pop().context("Missing fixture")?;
    assert!(sources.active("team", &current).await.is_err());
    sources.gol = Arc::new(MissingPin);
    assert!(!sources.active("team", &current).await?);
    sources.gol = Arc::new(OwnerDestinations);
    assert!(sources.active("team", &current).await?);
    assert!(sources.active("other", &current).await.is_err());

    sources.identity = identity(false);
    assert!(!sources.active("team", &current).await?);
    sources.identity = identity(true);
    sources.auth = TestAuthorization::new(AuthorizationDecision::Deny);
    assert!(!sources.active("team", &current).await?);
    sources.auth = TestAuthorization::new(AuthorizationDecision::Fail);
    assert!(sources.active("team", &current).await.is_err());
    current.version += 1;
    assert!(!sources.active("team", &current).await?);
    current.state = SourceState::Suspended;
    assert!(!sources.active("team", &current).await?);
    Ok(())
}

#[tokio::test]
async fn acquisition_stale_health_never_masks_a_withdrawn_grant() -> Result<()>
{
    let fixture = Arc::new(Fixture::default());
    let (mut sources, _) = service(
        &fixture,
        true,
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    sources.policy = Arc::new(profile()?);
    sources.gol = Arc::new(OwnerDestinations);
    let facts = background();
    let view = sources.view("team", "owner", &facts).await?;
    let visible = view.items.first().context("Missing source")?;
    assert_eq!(visible.status, "ready");
    assert_eq!(visible.spec, Some(spec()));
    let hidden = sources.view("team", "admin", &facts).await?;
    let item = hidden.items.first().context("Missing source")?;
    assert_eq!(item.id, "inbox");
    assert_eq!(item.state, SourceState::Active);
    assert!(item.spec.is_none());
    assert_eq!(item.status, "unavailable");
    sources.policy = Arc::new(SourcePolicy::default());
    let view = sources.view("team", "owner", &facts).await?;
    let item = view.items.first().context("Missing source")?;
    assert_eq!(item.status, "unavailable");
    assert!(item.spec.is_none());
    sources.change("team", "admin", &facts, command()).await?;
    Ok(())
}

#[tokio::test]
async fn acquisition_cannot_replace_an_inaccessible_binding() -> Result<()> {
    let fixture = Arc::new(Fixture {
        stale_pin: true,
        ..Fixture::default()
    });
    let (mut sources, _) = service(
        &fixture,
        true,
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    sources.policy = Arc::new(profile()?);
    sources.gol = Arc::new(OwnerDestinations);
    let update = Command {
        action: "update".into(),
        spec: Some(spec()),
        ..command()
    };
    let result = sources.change("team", "owner", &background(), update).await;
    assert!(matches!(result, Err(error) if error.is::<Denied>()));
    assert_eq!(fixture.writes.load(Ordering::Relaxed), 0);
    Ok(())
}
