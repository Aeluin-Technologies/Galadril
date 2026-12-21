//! Acquisition shares the audited upload journal, quarantine and permits.

use std::sync::atomic::{AtomicBool, Ordering};

use galadril_registry::domain::acquisition::SourceSpec;

use super::tests::{MemoryUploadStore, PermittedAdmission};
use super::*;
use crate::application::ports::upload_journal::fixture::{Journal, Policy};
use crate::application::ports::upload_policy::DocumentClaim;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, audit, identity,
};
use crate::domain::upload::Route;

const REVISION: &str = "0123456789abcdef01234567";

fn source() -> Source {
    Source {
        id: "weather".into(),
        version: 3,
        owner: "user_a".into(),
        state: SourceState::Active,
        spec: SourceSpec {
            connector: "file".into(),
            catalog_version: "1".into(),
            connection: "weather".into(),
            selection: "station".into(),
            interval_seconds: 300,
            group: "sales".into(),
            pipeline_id: "pipeline".into(),
            revision_id: REVISION.into(),
            source_id: "source".into(),
            ontology_id: "ontology".into(),
            symbol_key: "ontology::symbol".into(),
            file_name: "sample.txt".into(),
            media_type: "text/plain".into(),
            classification: "internal".into(),
            purpose: "analysis".into(),
            retention_days: 1,
        },
    }
}

struct Guard(AtomicBool);

#[async_trait::async_trait]
impl SourceGuard for Guard {
    async fn active(&self, session: &Session) -> Result<bool> {
        Ok(self.0.load(Ordering::Acquire) &&
            session.tenant == "tenant_a" &&
            session.owner == "user_a" &&
            session.group == "sales" &&
            session.issuer == "acquisition:weather:3")
    }
}

struct RevokeBeforeCopy;

#[async_trait::async_trait]
impl SourceGuard for RevokeBeforeCopy {
    async fn active(&self, session: &Session) -> Result<bool> {
        Ok(session.state != State::Promoting)
    }
}

struct PinnedPolicy;

#[async_trait::async_trait]
impl UploadPolicy for PinnedPolicy {
    async fn resolve(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        group: &str,
        file: &Declaration,
        key: &str,
    ) -> Result<Route> {
        let mut route = Policy
            .resolve(tenant, user, context, group, file, key)
            .await?;
        route.symbol_key = "ontology::symbol".into();
        route.revision_id = REVISION.into();
        Ok(route)
    }

    async fn document(
        &self,
        _: &str,
        _: &str,
        _: &QueryContext,
        _: DocumentClaim<'_>,
    ) -> Result<String> {
        bail!("Unexpected document")
    }
}

fn service(
    store: Arc<MemoryUploadStore>,
    journal: Arc<Journal>,
) -> UploadService {
    UploadService::new(
        store,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit().0,
        Arc::new(PermittedAdmission),
        journal,
        Arc::new(PinnedPolicy),
    )
}

#[tokio::test]
async fn guarded_readers_fail_closed_until_bound_and_on_revocation()
-> Result<()> {
    let journal = Arc::new(Journal::default());
    let readers = GuardedJournal::new(Arc::<Journal>::clone(&journal));
    let guard = Arc::new(Guard(AtomicBool::new(true)));
    let mut row = Session::fixture();
    row.state = State::Admitted;
    row.issuer = "acquisition:weather:3".into();
    row.tenant = "tenant_a".into();
    row.owner = "user_a".into();
    row.group = "sales".into();
    row.object = "tenant_a/raw/sales/object".into();
    row.extension = false;
    journal.reserve(&row, &QueryContext::default()).await?;
    ensure!(!readers.is_admitted(&row.tenant, &row.object).await?);
    readers.bind(Arc::<Guard>::clone(&guard))?;
    ensure!(readers.bind(Arc::<Guard>::clone(&guard)).is_err());
    ensure!(readers.is_admitted(&row.tenant, &row.object).await?);
    guard.0.store(false, Ordering::Release);
    ensure!(!readers.is_admitted(&row.tenant, &row.object).await?);
    ensure!(readers.find(&row.tenant, &row.staging).await?.is_none());
    ensure!(readers.save(&mut row).await.is_err());
    ensure!(readers.claim_expired(0).await.is_err());
    ensure!(
        readers
            .reserve(&row, &QueryContext::default())
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn authenticated_retirement_preserves_the_next_live_delivery()
-> Result<()> {
    let journal = Arc::new(Journal::default());
    let readers = GuardedJournal::new(Arc::<Journal>::clone(&journal));
    readers.bind(Arc::new(Guard(AtomicBool::new(true))))?;
    let facts = QueryContext::default();
    for (generation, active) in [(2, false), (3, true)] {
        let token = uuid::Uuid::new_v4().simple().to_string();
        let mut row = Session::fixture();
        row.tenant = "tenant_a".into();
        row.owner = "user_a".into();
        row.group = "sales".into();
        row.issuer = format!("acquisition:weather:{generation}");
        row.staging = format!("tenant_a/sales/{generation}");
        row.object = format!("tenant_a/raw/sales/{generation}");
        row.object_etag = "version".into();
        row.delivery_hash = Sha256::digest(token.as_bytes()).to_vec();
        row.context_hash = context_hash(&facts)?;
        row.state = State::Admitted;
        journal.reserve(&row, &facts).await?;
        let locator = DeliveryLocator {
            tenant: &row.tenant,
            object: &row.object,
            pipeline: &row.route.pipeline_id,
            revision: &row.route.revision_id,
            block: &row.route.block_id,
            target: &row.route.symbol_key,
            admission: &token,
        };
        let invalid = DeliveryLocator {
            admission: "00000000000000000000000000000000",
            ..locator
        };
        ensure!(matches!(readers.delivery(invalid).await?, Delivery::Denied));
        match readers.delivery(locator).await? {
            Delivery::Pending(_) if active => {},
            Delivery::Retired if !active => {},
            _ => bail!("Wrong outcome between publishing attempts"),
        }
        let mut published = row.clone();
        published.state = State::Published;
        journal.save(&mut published).await?;
        match readers.delivery(locator).await? {
            Delivery::Current(ticket) if active => {
                ensure!(ticket.0.object == row.object);
            },
            Delivery::Retired if !active => {},
            _ => bail!("Wrong delivery outcome"),
        }
        ensure!(
            readers.is_admitted(&row.tenant, &row.object).await? == active
        );
    }
    Ok(())
}

#[tokio::test]
async fn capture_replays_only_identical_observations() -> Result<()> {
    let store = Arc::new(MemoryUploadStore::default());
    let journal = Arc::new(Journal::default());
    let guard = Arc::new(Guard(AtomicBool::new(true)));
    let uploads = service(Arc::clone(&store), Arc::<Journal>::clone(&journal))
        .with_source_guard(Arc::<Guard>::clone(&guard));
    let context = QueryContext::default();
    let item = "a".repeat(64);
    let source = source();
    let capture =
        |bytes| uploads.capture("tenant_a", &source, &context, &item, bytes);
    capture(b"first".to_vec()).await?;
    capture(b"first".to_vec()).await?;
    ensure!(capture(b"other".to_vec()).await.is_err());
    ensure!(
        *store.observations.lock().ok().context("lock")? ==
            vec![("text/plain".into(), b"first".to_vec())]
    );
    ensure!(store.presigned_keys.lock().ok().context("lock")?.is_empty());
    let key = {
        let records = store.finalizations.lock().ok().context("lock")?;
        let [record] = records.as_slice() else {
            bail!("Expected one promotion")
        };
        ensure!(record.authn_issuer == "acquisition:weather:3");
        record.destination_key.clone()
    };
    let (session, _) = journal
        .by_object("tenant_a", &key)
        .await?
        .context("Missing admitted observation")?;
    ensure!(session.state == State::Admitted);
    ensure!(session.file.pipeline_id.as_deref() == Some("pipeline"));
    ensure!(session.file.revision_id.as_deref() == Some(REVISION));
    ensure!(session.file.source_id.as_deref() == Some("source"));
    ensure!(
        uploads
            .status(
                "tenant_a",
                "user_a",
                Origin::direct(&session.issuer),
                &context,
                &session.staging,
            )
            .await
            .is_err()
    );
    let mut evidence = Evidence {
        tenant: session.tenant.clone(),
        object_key: key,
        etag: session.object_etag.clone(),
        size: session.file.size,
        media_type: session.file.mime.clone(),
        owner: session.owner.clone(),
        issuer: session.issuer.clone(),
        viewers: Vec::new(),
        delegation_id: session.delegation.clone(),
        gol_admission: "unit-test-admission".into(),
        sha256: session.file.digest_hex()?,
        phase: Phase::Read,
        attempt_id: Uuid::new_v4().to_string(),
    };
    for phase in [Phase::Read, Phase::Publish, Phase::Published] {
        evidence.phase = phase;
        guard.0.store(false, Ordering::Release);
        ensure!(matches!(
            uploads.permit(&evidence).await?,
            Decision::Refused
        ));
        guard.0.store(true, Ordering::Release);
        ensure!(matches!(
            uploads.permit(&evidence).await?,
            Decision::Granted { .. }
        ));
    }
    guard.0.store(false, Ordering::Release);
    ensure!(capture(b"first".to_vec()).await.is_err());
    Ok(())
}

#[tokio::test]
async fn capture_rechecks_revocation_before_copy_and_on_retry() -> Result<()> {
    let store = Arc::new(MemoryUploadStore::default());
    let uploads = service(Arc::clone(&store), Arc::new(Journal::default()))
        .with_source_guard(Arc::new(RevokeBeforeCopy));
    for _ in 0..2 {
        ensure!(
            uploads
                .capture(
                    "tenant_a",
                    &source(),
                    &QueryContext::default(),
                    &"a".repeat(64),
                    b"first".to_vec(),
                )
                .await
                .is_err()
        );
    }
    ensure!(store.observations.lock().ok().context("lock")?.len() == 1);
    ensure!(store.finalizations.lock().ok().context("lock")?.is_empty());
    Ok(())
}

#[tokio::test]
async fn capture_rejects_invalid_input_before_storage() -> Result<()> {
    let store = Arc::new(MemoryUploadStore::default());
    let uploads = service(Arc::clone(&store), Arc::new(Journal::default()));
    let context = QueryContext::default();
    let item = "1".repeat(64);
    let mut source = source();
    let bytes = b"first".to_vec();
    ensure!(
        uploads
            .capture("tenant_a", &source, &context, &item, bytes.clone())
            .await
            .is_err()
    );
    let uploads =
        uploads.with_source_guard(Arc::new(Guard(AtomicBool::new(true))));
    for (tenant, id, body) in [
        ("tenant_b", item.clone(), bytes.clone()),
        ("tenant_a", "F".repeat(64), bytes.clone()),
        ("tenant_a", item.clone(), Vec::new()),
        ("tenant_a", item.clone(), vec![0; 8 * 1024 * 1024 + 1]),
    ] {
        ensure!(
            uploads
                .capture(tenant, &source, &context, &id, body)
                .await
                .is_err()
        );
    }
    source.spec.symbol_key = "ontology::other".into();
    ensure!(
        uploads
            .capture("tenant_a", &source, &context, &item, bytes)
            .await
            .is_err()
    );
    ensure!(store.observations.lock().ok().context("lock")?.is_empty());
    ensure!(store.finalizations.lock().ok().context("lock")?.is_empty());
    Ok(())
}
