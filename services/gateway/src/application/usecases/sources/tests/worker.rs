//! Exercise worker leases, live admission and delivery without a live broker.

use std::collections::BTreeMap;
use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

use secrecy::zeroize::Zeroizing;

use super::management::{OwnerDestinations, head, profile};
use super::*;
use crate::application::ports::source_status::Lease;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, audit, identity,
};
use crate::application::usecases::source_worker::{
    Acquisition, Capture, Guard, Job, Receipt,
};
use crate::application::usecases::uploads::SourceGuard;
use crate::domain::upload::{Declaration, Session};

const WORKER: &str = "north-a";
const REPLICA: &str = "replica-one";
const BODY: &[u8] = b"hello";

fn worker_key() -> Zeroizing<[u8; 32]> {
    let seed = uuid::Uuid::new_v4();
    Zeroizing::new(Sha256::digest(seed.as_bytes()).into())
}

struct Fixture {
    registry: Mutex<Sources>,
    checked: AtomicBool,
    revoke_on_check: AtomicBool,
    fail_capture: AtomicBool,
    captures: AtomicUsize,
    outcomes: Mutex<Vec<String>>,
}

impl Fixture {
    fn revoke(&self) -> Result<()> {
        let mut rows = self.registry.lock().ok().context("Registry lock")?;
        let source = rows.items.first_mut().context("Missing fixture")?;
        source.version += 1;
        source.state = SourceState::Revoked;
        Ok(())
    }

    fn outcomes(&self) -> Result<Vec<String>> {
        Ok(self.outcomes.lock().ok().context("Outcome lock")?.clone())
    }
}

#[async_trait::async_trait]
impl SourceRegistry for Fixture {
    async fn get(&self, tenant: &str) -> Result<Sources> {
        let mut rows = self.registry.lock().ok().context("Lock")?.clone();
        if tenant != "team" {
            rows.items.clear();
        }
        Ok(rows)
    }

    async fn change(
        &self,
        _: &str,
        _: &str,
        _: &str,
        _: SourceChange,
    ) -> Result<Sources> {
        bail!("Read-only worker")
    }
}

fn lease(source: &Source) -> Lease {
    Lease {
        token: format!("{:x}", Sha256::digest(source.id.as_bytes())),
        probe: source.state != SourceState::Active,
    }
}

#[async_trait::async_trait]
impl SourceStatusStore for Fixture {
    async fn reserve_nonce(&self, _: &str, _: &str, _: &str) -> Result<()> {
        bail!("Unexpected authentication")
    }

    async fn status(&self, _: &str, _: &Source) -> Result<String> {
        Ok("idle".into())
    }

    async fn probe(&self, _: &str, _: &Source, _: u32) -> Result<()> {
        bail!("Unexpected scheduling")
    }

    async fn claim(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        min_interval_seconds: u32,
    ) -> Result<Option<Lease>> {
        ensure!(min_interval_seconds == 5);
        ensure!(tenant == "team" && worker == WORKER && replica == REPLICA);
        Ok(Some(lease(source)))
    }

    async fn check(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        token: &str,
    ) -> Result<Lease> {
        ensure!(tenant == "team" && worker == WORKER && replica == REPLICA);
        let expected = lease(source);
        ensure!(token == expected.token, "Foreign token");
        ensure!(!self.checked.swap(true, Ordering::SeqCst), "Lease replay");
        if self.revoke_on_check.load(Ordering::SeqCst) {
            self.revoke()?;
        }
        Ok(expected)
    }

    async fn finish(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        token: &str,
        result: &str,
    ) -> Result<()> {
        ensure!(tenant == "team" && worker == WORKER && replica == REPLICA);
        ensure!(token == lease(source).token);
        ensure!(self.checked.load(Ordering::SeqCst));
        self.outcomes
            .lock()
            .ok()
            .context("Outcome lock")?
            .push(result.to_string());
        Ok(())
    }
}

#[async_trait::async_trait]
impl Capture for Fixture {
    async fn capture(
        &self,
        tenant: &str,
        source: &Source,
        context: &QueryContext,
        observation: &str,
        bytes: Vec<u8>,
    ) -> Result<()> {
        self.captures.fetch_add(1, Ordering::SeqCst);
        ensure!(self.checked.load(Ordering::SeqCst));
        ensure!(tenant == "team" && source.owner == "owner");
        ensure!(source.state == SourceState::Active);
        ensure!(!context.internal_device && !context.mfa_verified);
        ensure!(bytes == BODY);
        ensure!(observation == format!("{:x}", Sha256::digest(BODY)));
        ensure!(
            !self.fail_capture.load(Ordering::SeqCst),
            "Store unavailable"
        );
        Ok(())
    }
}

struct Harness {
    fixture: Arc<Fixture>,
    auth: Arc<TestAuthorization>,
    service: Arc<SourceService>,
    worker: Acquisition,
}

impl Harness {
    fn new(rows: Sources) -> Result<Self> {
        let fixture = Arc::new(Fixture {
            registry: Mutex::new(rows),
            checked: AtomicBool::new(false),
            revoke_on_check: AtomicBool::new(false),
            fail_capture: AtomicBool::new(false),
            captures: AtomicUsize::new(0),
            outcomes: Mutex::new(Vec::new()),
        });
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        let service = Arc::new(SourceService {
            registry: Arc::<Fixture>::clone(&fixture),
            gol: Arc::new(OwnerDestinations),
            auth: Arc::<TestAuthorization>::clone(&auth),
            identity: identity(true),
            policy: Arc::new(profile()?),
            status: Arc::<Fixture>::clone(&fixture),
            audit: audit().0,
        });
        let worker = Acquisition::new(
            Arc::clone(&service),
            Arc::<Fixture>::clone(&fixture),
            Arc::<Fixture>::clone(&fixture),
            BTreeMap::from([(WORKER.into(), worker_key())]),
        )?;
        Ok(Self {
            fixture,
            auth,
            service,
            worker,
        })
    }

    async fn job(&self) -> Result<Job> {
        let jobs = self.worker.poll(WORKER, REPLICA).await?;
        let mut leased = jobs.into_iter().filter(|j| !j.token.is_empty());
        let job = leased.next().context("Expected one lease")?;
        ensure!(leased.next().is_none(), "Unbounded lease batch");
        Ok(job)
    }

    async fn finish(&self, receipt: Receipt, bytes: &[u8]) -> Result<()> {
        self.worker
            .finish(WORKER, REPLICA, receipt, bytes.to_vec())
            .await
    }
}

fn receipt(job: &Job, outcome: &str, bytes: &[u8]) -> Receipt {
    Receipt {
        id: job.id.clone(),
        version: job.version,
        token: job.token.clone(),
        outcome: outcome.into(),
        identity: (!bytes.is_empty())
            .then(|| format!("{:x}", Sha256::digest(bytes))),
    }
}

#[tokio::test]
async fn acquisition_delivers_once_after_a_bound_lease() -> Result<()> {
    let harness = Harness::new(head())?;
    let job = harness.job().await?;
    ensure!(job.id == "inbox" && job.version == 3 && !job.probe);
    ensure!(job.connection == "inbox" && job.selection == "inbox");
    ensure!(job.max_bytes == 2048);
    let wire = serde_json::to_value(&job)?;
    ensure!(wire.as_object().context("Invalid job")?.len() == 9);
    ensure!(wire.get("maxBytes") == Some(&serde_json::json!(2048)));
    ensure!(job.family == "infrastructure" && job.driver == "http");
    let send = || harness.finish(receipt(&job, "success", BODY), BODY);
    send().await?;
    ensure!(send().await.is_err());
    ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 1);
    ensure!(harness.fixture.outcomes()? == ["success"]);
    Ok(())
}

#[tokio::test]
async fn acquisition_denies_missing_and_unassigned_keys() -> Result<()> {
    let harness = Harness::new(head())?;
    let new = |keys| {
        Acquisition::new(
            Arc::clone(&harness.service),
            Arc::<Fixture>::clone(&harness.fixture),
            Arc::<Fixture>::clone(&harness.fixture),
            keys,
        )
    };
    ensure!(new(BTreeMap::new()).is_err());
    ensure!(
        new(BTreeMap::from([(WORKER.into(), Zeroizing::new([0; 32]))]))
            .is_err()
    );
    let key = worker_key();
    ensure!(
        new(BTreeMap::from([
            (WORKER.into(), key.clone()),
            ("unassigned".into(), key),
        ]))
        .is_err()
    );
    ensure!(harness.worker.key("unknown").is_none());
    ensure!(harness.worker.poll("unknown", REPLICA).await.is_err());
    Ok(())
}

#[tokio::test]
async fn acquisition_settles_denied_work_and_failed_captures() -> Result<()> {
    let harness = Harness::new(head())?;
    harness
        .auth
        .denied_permissions
        .lock()
        .ok()
        .context("Authorizer")?
        .push(Permission::Ingest);
    ensure!(harness.worker.poll(WORKER, REPLICA).await?.is_empty());
    ensure!(harness.fixture.outcomes()? == ["error"]);
    ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 0);

    let harness = Harness::new(head())?;
    let job = harness.job().await?;
    harness.fixture.fail_capture.store(true, Ordering::SeqCst);
    let result = receipt(&job, "success", BODY);
    ensure!(harness.finish(result, BODY).await.is_err());
    ensure!(harness.fixture.outcomes()? == ["error"]);
    ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 1);
    Ok(())
}

#[tokio::test]
async fn acquisition_never_captures_probe_or_failure_bytes() -> Result<()> {
    for (state, outcome) in [
        (SourceState::Validated, "success"),
        (SourceState::Suspended, "success"),
        (SourceState::Active, "retry"),
        (SourceState::Active, "error"),
        (SourceState::Active, "rejected"),
        (SourceState::Active, "absent"),
    ] {
        for bytes in [BODY, &[]] {
            let mut rows = head();
            rows.items.first_mut().context("Missing fixture")?.state = state;
            let harness = Harness::new(rows)?;
            let job = harness.job().await?;
            ensure!(job.probe == (state != SourceState::Active));
            let result =
                harness.finish(receipt(&job, outcome, bytes), bytes).await;
            if bytes.is_empty() {
                result?;
                ensure!(harness.fixture.outcomes()? == [outcome]);
            } else {
                ensure!(result.is_err());
            }
            ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 0);
        }
    }
    Ok(())
}

#[tokio::test]
async fn acquisition_denies_unbound_or_malformed_delivery() -> Result<()> {
    for change in [
        |r: &mut Receipt| r.version += 1,
        |r: &mut Receipt| r.id.push('x'),
        |r: &mut Receipt| r.token = "0".repeat(64),
        |r: &mut Receipt| r.identity = None,
        |r: &mut Receipt| r.identity = Some("a".repeat(64)),
        |r: &mut Receipt| r.outcome = "unknown".into(),
    ] {
        let harness = Harness::new(head())?;
        let job = harness.job().await?;
        let mut result = receipt(&job, "success", BODY);
        change(&mut result);
        ensure!(harness.finish(result, BODY).await.is_err());
        ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 0);
    }
    for bytes in [vec![0; 2049], Vec::new()] {
        let harness = Harness::new(head())?;
        let job = harness.job().await?;
        let result = receipt(&job, "success", &bytes);
        ensure!(harness.finish(result, &bytes).await.is_err());
        ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 0);
    }
    Ok(())
}

#[tokio::test]
async fn acquisition_fences_foreign_workers_and_replicas() -> Result<()> {
    let harness = Harness::new(head())?;
    let job = harness.job().await?;
    for (worker, replica) in [("west", REPLICA), (WORKER, "replica-two")] {
        let result = receipt(&job, "success", BODY);
        ensure!(
            harness
                .worker
                .finish(worker, replica, result, BODY.to_vec())
                .await
                .is_err()
        );
    }
    ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 0);
    Ok(())
}

#[tokio::test]
async fn acquisition_rechecks_revocation_at_each_boundary() -> Result<()> {
    let harness = Harness::new(head())?;
    harness.fixture.revoke()?;
    ensure!(harness.worker.poll(WORKER, REPLICA).await?.is_empty());
    for during_check in [false, true] {
        let harness = Harness::new(head())?;
        let job = harness.job().await?;
        if during_check {
            harness
                .fixture
                .revoke_on_check
                .store(true, Ordering::SeqCst);
        } else {
            harness.fixture.revoke()?;
        }
        let result = receipt(&job, "success", BODY);
        ensure!(harness.finish(result, BODY).await.is_err());
        ensure!(harness.fixture.captures.load(Ordering::SeqCst) == 0);
    }
    Ok(())
}

#[tokio::test]
async fn acquisition_polls_one_due_lease_without_starving_peers() -> Result<()>
{
    let mut rows = head();
    let source = rows.items.pop().context("Missing fixture")?;
    rows.items = (0..32)
        .map(|index| Source {
            id: format!("inbox-{index}"),
            ..source.clone()
        })
        .collect();
    let harness = Harness::new(rows)?;
    let mut seen = BTreeSet::new();
    for _ in 0..32 {
        seen.insert(harness.job().await?.id);
    }
    ensure!(seen.len() == 32, "Repeated preference for early sources");
    harness
        .fixture
        .registry
        .lock()
        .ok()
        .context("Registry lock")?
        .items
        .push(source);
    ensure!(harness.worker.poll(WORKER, REPLICA).await.is_err());
    Ok(())
}

fn session() -> Result<Session> {
    let s = spec();
    let mut row = Session::fixture();
    row.route = destination(&s).route.context("Missing route")?;
    row.issuer = "acquisition:inbox:3".into();
    row.tenant = "team".into();
    row.owner = "owner".into();
    row.group = s.group;
    row.file = Declaration::fixture(&s.file_name);
    row.file.pipeline_id = Some(s.pipeline_id);
    row.file.revision_id = Some(s.revision_id);
    row.file.source_id = Some(s.source_id);
    Ok(row)
}

#[tokio::test]
async fn acquisition_guard_requires_exact_live_provenance() -> Result<()> {
    let harness = Harness::new(head())?;
    let guard = Guard(Arc::downgrade(&harness.service));
    let original = session()?;
    ensure!(guard.active(&original).await?);
    for change in [
        |s: &mut Session| s.issuer = "acquisition:inbox:2".into(),
        |s: &mut Session| s.issuer = "acquisition:inbox:03".into(),
        |s: &mut Session| s.issuer = "acquisition:other:3".into(),
        |s: &mut Session| s.tenant.push('x'),
        |s: &mut Session| s.owner.push('x'),
        |s: &mut Session| s.group.push('x'),
        |s: &mut Session| s.route.attach_only = true,
        |s: &mut Session| s.route.symbol_key.push('x'),
        |s: &mut Session| s.route.pipeline_id.push('x'),
        |s: &mut Session| s.file.revision_id = None,
        |s: &mut Session| s.file.name.push('x'),
        |s: &mut Session| s.file.mime.push('x'),
        |s: &mut Session| s.file.size = 2049,
        |s: &mut Session| s.extension = true,
    ] {
        let mut altered = original.clone();
        change(&mut altered);
        ensure!(!matches!(guard.active(&altered).await, Ok(true)));
    }
    harness.fixture.revoke()?;
    ensure!(!matches!(guard.active(&original).await, Ok(true)));
    drop(harness);
    ensure!(guard.active(&original).await.is_err());
    Ok(())
}
