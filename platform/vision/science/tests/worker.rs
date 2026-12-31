//! Run the real worker against an activated study, without a broker.

mod gateway;

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

use galadril_vision::admission::PipelineCommand;
use galadril_vision::gol::GolPublicationGate;
use galadril_vision::publication::{Publication, PublicationCatalog};
use galadril_vision::worker_service::{DeliveryOutcome, ScientificBinding};
use gateway::{ADMISSION, Gateway};
use serde_json::json;
use vision_orchestration::wire::{Requirements, ResourceVector, RuntimeName};
use vision_science::{RecoveryAuthority, RecoveryStep, RecoveryWorker};

use super::*;

// Match the adjacent activation fixture. The lease must outlive the entire
// contender rendezvous and the separate transactions before checkpointing.
const CLAIM_LIFETIME: Duration = Duration::from_secs(60);
const CONTENDER_BUDGET: Duration = Duration::from_secs(15);
const EXPIRY_GRACE: Duration = Duration::from_secs(20);

#[derive(Default)]
struct Owner {
    deny_commit: AtomicBool,
    deny_send: AtomicBool,
    deny_terminal: AtomicBool,
    result_checked: AtomicBool,
    terminal_checks: AtomicUsize,
}

struct Permit<'a>(&'a Owner, Option<RecoveryStep>);

impl Guard for Permit<'_> {
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        _: &Command,
        _: Action<'_>,
        _: Option<&State>,
    ) -> bool {
        let committing = stage == Stage::Commit && rights == Rights::Current;
        match self.1 {
            Some(RecoveryStep::Complete) if committing => {
                !self.0.deny_commit.swap(false, Ordering::SeqCst)
            },
            Some(RecoveryStep::ObserveResult) => {
                if committing {
                    self.0.result_checked.store(true, Ordering::SeqCst);
                }
                !self.0.deny_send.swap(false, Ordering::SeqCst)
            },
            Some(RecoveryStep::ObserveLineage)
                if committing &&
                    self.0.result_checked.swap(false, Ordering::SeqCst) =>
            {
                self.0.terminal_checks.fetch_add(1, Ordering::SeqCst);
                !self.0.deny_terminal.swap(false, Ordering::SeqCst)
            },
            _ => true,
        }
    }
}

impl Authority for Owner {
    type Permit<'a> = Permit<'a>;

    fn admit(
        &self,
        c: &Command,
        _: Action<'_>,
    ) -> Result<Permit<'_>, Refused> {
        (c.fence == 1 && c.authority == [1; 32])
            .then_some(Permit(self, None))
            .ok_or(Refused)
    }
}

impl RecoveryAuthority for Owner {
    type RecoveryPermit<'a> = Permit<'a>;

    fn admit_recovery(
        &self,
        _: &Command,
        _: Head,
        event: &PipelineCommand,
        step: RecoveryStep,
    ) -> Result<Permit<'_>, Refused> {
        (event.lineage() == Some("authorized"))
            .then_some(Permit(self, Some(step)))
            .ok_or(Refused)
    }
}

fn input(series: &str, proof: &str) -> Result<PipelineCommand> {
    let value = json!({
        "schema_version":1,"event_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "occurred_at":"2026-12-05T10:00:00Z",
        "tenant_id":"tenant0","pipeline":"tenant0/trial/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "step":"estimate","step_type":"causal","resource_class":"causal",
        "lineage":proof,
        "payload":{"record":{"tenant_id":"tenant0","storage_path":"s3://lake/tenant0/raw/file","series":series}}
    });
    Ok(PipelineCommand::decode(&serde_json::to_vec(&value)?)?)
}

// Observe the database clock without holding either business lock. Only
// an expired owner may be replaced, including after an unclean restart.
async fn expired(
    conn: &mut sqlx::PgConnection,
    execution: &ExecutionCommand,
) -> Result<Option<String>> {
    const REMAINING: &str = "
        SELECT EXTRACT(epoch FROM lease_expires_at - clock_timestamp())::float8,
               prepared_result_wire
        FROM public.pipeline_executions
        WHERE idempotency_key=$1 AND status='running' AND study_anchor IS NOT NULL
          AND result IS NULL AND result_checkpoint IS NULL";
    tokio::time::timeout(CLAIM_LIFETIME + EXPIRY_GRACE, async {
        loop {
            let mut tx = tenant(conn, "tenant0").await?;
            sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
                .execute(&mut *tx)
                .await?;
            let (remaining, prepared): (f64, Option<String>) =
                sqlx::query_as(REMAINING)
                    .bind(execution.idempotency_key())
                    .fetch_one(&mut *tx)
                    .await?;
            tx.commit().await?;
            if remaining <= 0.0 {
                return Ok(prepared);
            }
            tokio::time::sleep(Duration::try_from_secs_f64(remaining)?).await;
        }
    })
    .await?
}

// A denied observation must leave the exact durable completion visible to
// the study owner. An earlier failure (including lease loss) is not evidence
// that the publication boundary rejected the observation.
async fn verify_committed(
    conn: &mut sqlx::PgConnection,
    execution: &ExecutionCommand,
    prepared: &str,
) -> Result<()> {
    let mut tx = tenant(conn, "tenant0").await?;
    sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
        .execute(&mut *tx)
        .await?;
    let committed: bool = sqlx::query_scalar(
        "SELECT status='completed' AND result_wire=$2
             AND result_checkpoint IS NOT NULL AND prepared_result_wire IS NULL
         FROM public.pipeline_executions
         WHERE idempotency_key=$1 AND study_anchor IS NOT NULL",
    )
    .bind(execution.idempotency_key())
    .bind(prepared)
    .fetch_one(&mut *tx)
    .await?;
    ensure!(
        committed,
        "observation denial must preserve the sealed result"
    );
    tx.commit().await?;
    Ok(())
}

// Use the address that the fixture verified, including any port remapped
// when the database restarted.
async fn recovery_ledger(
    options: &sqlx::postgres::PgConnectOptions,
    connections: u32,
    duration: LeaseDuration,
) -> Result<PostgresExecutionLedger> {
    let url = format!(
        "postgres://galadril_app:vision_contract@{}:{}/galadril_dev",
        options.get_host(),
        options.get_port()
    );
    Ok(PostgresExecutionLedger::connect(
        &url,
        NonZeroU32::new(connections).ok_or(Refused)?,
        duration,
    )
    .await?)
}

// Keep the runtime definition and its serialization together. Publication
// identity includes a digest of the original bytes.
fn trial_catalog(id: PublicationId) -> Result<PublicationCatalog> {
    let pipeline = json!({"sources":[{"id":"trial","topic":"raw","schema_path":"trial.avsc"}],
        "pipeline":[{"step":"estimate","type":"causal","input_from":["trial"],
            "params":{"gol_transfer_symbol_key":"trial::Study"}}]});
    let publication = Publication::from_runtime_definition(
        id,
        &serde_json::to_vec(&pipeline)?,
    )?;
    Ok(PublicationCatalog::new([publication])?)
}

fn causal_execution()
-> Result<(PublicationCatalog, ScientificBinding, ExecutionCommand)> {
    let event = input("oats", "authorized")?;
    let id = event.identity().clone();
    let catalog = trial_catalog(id.clone())?;
    let binding = ScientificBinding::causal(
        id.clone(),
        RuntimeName::try_from("estimate")?,
        RuntimeName::try_from("approved-causal")?,
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?,
    );
    let execution = ExecutionCommand::new(
        id,
        event.event_id(),
        event.correlation_id(),
        event.step_id(),
        0,
    )?
    .with_sink_scope(ADMISSION, event.payload())?;
    Ok((catalog, binding, execution))
}

// Lose the first checkpoint acknowledgement. Only one contender may stage.
async fn interrupt_checkpoint(
    worker: &RecoveryWorker<'_, Owner>,
    gate: &Gateway,
) -> Result<()> {
    let recover = |event| worker.handle(event, GolPublicationGate::new(gate));
    gate.fail_issue.store(true, Ordering::SeqCst);
    let first_input = input("oats", "authorized")?;
    let second_input = input("oats", "authorized")?;
    let (first_try, competitor) =
        tokio::time::timeout(CONTENDER_BUDGET, async {
            tokio::join!(recover(first_input), async {
                gate.issuing.notified().await;
                let other = recover(second_input).await;
                gate.interrupt.notify_one();
                other
            })
        })
        .await?;
    ensure!(first_try.is_err() && competitor.is_err());
    ensure!(
        !gate.fail_issue.load(Ordering::SeqCst),
        "issuer was not reached: {first_try:?} {competitor:?}"
    );
    ensure!(gate.issued.lock().map_err(|_| Refused)?.len() == 1);
    Ok(())
}

// Construct the command before checking a refusal. A malformed fixture must
// fail the test, even when the worker is expected to reject the request.
async fn verify_denials(
    worker: &RecoveryWorker<'_, Owner>,
    gate: &Gateway,
    owner: &Owner,
    conn: &mut sqlx::PgConnection,
    execution: &ExecutionCommand,
) -> Result<()> {
    let recover = |event| worker.handle(event, GolPublicationGate::new(gate));
    let prepared = expired(conn, execution).await?.ok_or(Refused)?;
    owner.deny_commit.store(true, Ordering::SeqCst);
    ensure!(recover(input("oats", "authorized")?).await.is_err());
    ensure!(!owner.deny_commit.load(Ordering::SeqCst));
    ensure!(expired(conn, execution).await?.as_ref() == Some(&prepared));
    owner.deny_send.store(true, Ordering::SeqCst);
    ensure!(recover(input("oats", "authorized")?).await.is_err());
    ensure!(
        !owner.deny_send.load(Ordering::SeqCst),
        "recovery stopped before the result authorization"
    );
    verify_committed(conn, execution, &prepared).await
}

async fn verify_replay(
    worker: &RecoveryWorker<'_, Owner>,
    gate: &Gateway,
    owner: &Owner,
) -> Result<()> {
    let recover = |event| worker.handle(event, GolPublicationGate::new(gate));
    // Interrupt only the lineage following a verified result. An earlier
    // running event cannot consume the refusal or count as a terminal check.
    ensure!(!owner.result_checked.load(Ordering::SeqCst));
    ensure!(owner.terminal_checks.load(Ordering::SeqCst) == 0);
    ensure!(gate.issued.lock().map_err(|_| Refused)?.len() == 3);
    gate.restored.store(false, Ordering::SeqCst);
    owner.deny_terminal.store(true, Ordering::SeqCst);
    ensure!(recover(input("oats", "authorized")?).await.is_err());
    ensure!(gate.restored.swap(false, Ordering::SeqCst));
    ensure!(!owner.deny_terminal.load(Ordering::SeqCst));
    ensure!(owner.terminal_checks.load(Ordering::SeqCst) == 1);

    ensure!(
        recover(input("oats", "authorized")?).await? ==
            DeliveryOutcome::Replayed
    );
    ensure!(gate.restored.load(Ordering::SeqCst));
    ensure!(owner.terminal_checks.load(Ordering::SeqCst) == 2);
    {
        let issued = gate.issued.lock().map_err(|_| Refused)?;
        ensure!(
            issued.len() == 3 &&
                issued.windows(2).all(|pair| pair.first() == pair.last())
        );
    }
    Ok(())
}

#[tokio::test]
async fn recover_pending_checkpoint_and_completed_study() -> Result<()> {
    let (old, new) = dossiers().await?;
    let (db, options) = start().await?;
    let mut conn = connect(&options).await?;
    sqlx::raw_sql(include_str!("../../../eskg/postgres/schema.sql"))
        .execute(&mut conn)
        .await?;
    sqlx::raw_sql(include_str!("../binding.sql"))
        .execute(&mut conn)
        .await?;
    const { assert!(CLAIM_LIFETIME.as_secs() > CONTENDER_BUDGET.as_secs()) };
    let duration = LeaseDuration::new(CLAIM_LIFETIME)?;
    let ledger = recovery_ledger(&options, 2, duration).await?;
    let (catalog, binding, execution) = causal_execution()?;
    let Claim::Acquired(lease) = ledger.claim_execution(&execution).await?
    else {
        anyhow::bail!("claim")
    };
    let owner = Owner::default();
    let first = command(&old, &execution, Head::GENESIS)?;
    let study = Study::bind(&owner, &old, &first, &execution, CACHE)?;
    let at = study.record(connect(&options).await?).await?;
    let pin = study
        .activate(connect(&options).await?, &lease, &old.candidate(at))
        .await?;
    let gate = Gateway::default();
    let worker = RecoveryWorker::new(
        &study, pin, &options, &catalog, &binding, duration,
    );
    let recover = |input| worker.handle(input, GolPublicationGate::new(&gate));
    ensure!(recover(input("barley", "authorized")?).await.is_err());
    ensure!(recover(input("oats", "foreign")?).await.is_err());
    ensure!(ledger.effect_result(&lease).await.is_err());

    ensure!(expired(&mut conn, &execution).await?.is_none());
    interrupt_checkpoint(&worker, &gate).await?;
    ensure!(ledger.claim_execution(&execution).await.is_err());
    ledger.close().await;
    drop(conn);
    let options = crash_and_reopen(&db).await?;
    let worker = RecoveryWorker::new(
        &study, pin, &options, &catalog, &binding, duration,
    );
    let mut conn = connect(&options).await?;
    verify_denials(&worker, &gate, &owner, &mut conn, &execution).await?;
    verify_replay(&worker, &gate, &owner).await?;
    let fresh = recovery_ledger(&options, 1, duration).await?;
    ensure!(fresh.lookup_completed(&execution).await?.is_none());
    ensure!(fresh.claim_execution(&execution).await.is_err());
    let successor = claim(&fresh, 15).await?;
    let second = command(&new, successor.command(), pin)?;
    let update =
        Study::bind(&owner, &new, &second, successor.command(), CACHE)?;
    let at = update.record(connect(&options).await?).await?;
    let retry = |event| worker.handle(event, GolPublicationGate::new(&gate));
    gate.restored.store(false, Ordering::SeqCst);
    ensure!(retry(input("oats", "authorized")?).await.is_err());
    let next = update
        .activate(connect(&options).await?, &successor, &new.candidate(at))
        .await?;
    ensure!(next.position == pin.position + 1);
    ensure!(retry(input("oats", "authorized")?).await.is_err());
    ensure!(!gate.restored.load(Ordering::SeqCst));
    println!(
        "WORKER_RECOVERY contenders=2 checkpoint_calls=3 distinct_wires=1 wal_restarts=1 stale_refusals=2"
    );
    Ok(())
}
