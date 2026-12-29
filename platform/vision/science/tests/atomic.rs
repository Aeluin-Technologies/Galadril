//! Real Vision claims, PostgreSQL and GOL receipts under controlled rights.

mod boundary;
mod worker;

use std::cell::Cell;
use std::num::NonZeroU32;
use std::time::Duration;

use anyhow::{Result, ensure};
use eskg_core::Key;
use eskg_postgres::*;
use eskg_science::Dossier;
use eskg_storage_fixture::{connect, crash_and_reopen, start, tenant};
use galadril_vision::ledger::{
    Claim, ExecutionCommand, ExecutionLease, ExecutionLedger, LeaseDuration,
};
use galadril_vision::ledger_postgres::PostgresExecutionLedger;
use galadril_vision::publication::PublicationId;
use galadril_vision::{StagingAdmission, StudyExecution};
use uuid::Uuid;
use vision_science::{Study, activation_request};

const CACHE: [u8; 32] = [9; 32];

struct Host {
    deny: Cell<Option<Stage>>,
    refused: Cell<Option<Stage>>,
}

impl Authority for Host {
    type Permit<'a> = &'a Self;

    fn admit(
        &self,
        command: &Command,
        _: Action<'_>,
    ) -> Result<Self::Permit<'_>, Refused> {
        (command.fence == 1 && command.authority == [1; 32])
            .then_some(self)
            .ok_or(Refused)
    }
}

impl Guard for &Host {
    fn check(
        &self,
        _: Rights,
        stage: Stage,
        _: &Command,
        _: Action<'_>,
        _: Option<&State>,
    ) -> bool {
        if self.deny.get() == Some(stage) {
            self.refused.set(Some(stage));
            return false;
        }
        true
    }
}

fn key(name: &str) -> Result<Key> {
    Key::new(name).map_err(|_| anyhow::anyhow!("invalid key"))
}

fn command(
    study: &Dossier,
    execution: &ExecutionCommand,
    expected: Head,
) -> Result<Command> {
    Ok(Command {
        scope: Scope {
            tenant: key("tenant0")?,
            domain: key("oats")?,
            principal: key("reader")?,
            workload: key("worker")?,
            grant: key("delegated")?,
            owner: key("owner")?,
            installation: key("installation")?,
            workspace: key("workspace")?,
            collection: key("collection")?,
            purpose: key("audit")?,
            destination: key("laboratory")?,
            operation: key("study.estimate.v1")?,
        },
        request: activation_request(execution, CACHE)?,
        business: key(study.run())?,
        expected,
        fence: 1,
        authority: [1; 32],
        definition: [2; 32],
        cut: study.cut(),
        payload: study.manifest().clone(),
    })
}

async fn claim(
    ledger: &PostgresExecutionLedger,
    id: u128,
) -> Result<ExecutionLease> {
    let publication =
        PublicationId::new("tenant0", "pipeline", "revision-00000000001")?;
    let execution = ExecutionCommand::new(
        publication,
        Uuid::from_u128(id),
        Uuid::from_u128(2),
        "infer",
        0,
    )?
    .with_sink_scope("approved", &serde_json::Map::new())?;
    let Claim::Acquired(lease) = ledger.claim_execution(&execution).await?
    else {
        anyhow::bail!("missing exclusive lease");
    };
    Ok(lease)
}

async fn marker(
    conn: &mut sqlx::PgConnection,
    lease: &ExecutionLease,
    expected: Option<Head>,
) -> Result<()> {
    let mut tx = tenant(conn, "tenant0").await?;
    sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
        .execute(&mut *tx)
        .await?;
    let intact: bool = sqlx::query_scalar(
        "SELECT status='running' AND sink_effect_committed = ($2::bytea IS NOT NULL)
           AND (effect_marker_xid IS NOT NULL) = sink_effect_committed
           AND study_anchor IS NOT DISTINCT FROM $2
           AND effect_result IS NOT DISTINCT FROM
               CASE WHEN $2 IS NOT NULL THEN jsonb_build_object(
                    'status','success','cache_key',encode($3,'hex')) END
         FROM public.pipeline_executions WHERE idempotency_key=$1",
    )
    .bind(lease.command().idempotency_key())
    .bind(expected.map(|head| head.digest.to_vec()))
    .bind(CACHE.as_slice())
    .fetch_one(&mut *tx).await?;
    ensure!(intact);
    tx.commit().await?;
    Ok(())
}

// Both isolation tests replay the same study. Run the actual provider once
// per Bazel test process so two workers cannot race on worker.json. Each
// consumer independently validates its dossiers against the pinned archive.
async fn dossiers() -> Result<(Dossier, Dossier)> {
    static REPLAY: tokio::sync::OnceCell<Vec<u8>> =
        tokio::sync::OnceCell::const_new();
    let raw = REPLAY
        .get_or_try_init(|| async {
            let replay = tokio::process::Command::new(
                "platform/amarth/tests/replay_trial",
            )
            .kill_on_drop(true)
            .output()
            .await?;
            ensure!(replay.status.success());
            Ok::<_, anyhow::Error>(replay.stdout)
        })
        .await?;
    Ok(paired_fixture::verified_replays(raw).map_err(|_| Refused)?)
}

#[tokio::test]
async fn activation_and_execution_share_one_decision() -> Result<()> {
    let (old, new) = dossiers().await?;
    let (db, options) = start().await?;
    let mut conn = connect(&options).await?;
    sqlx::raw_sql(include_str!("../../../eskg/postgres/schema.sql"))
        .execute(&mut conn)
        .await?;
    sqlx::raw_sql(include_str!("../binding.sql"))
        .execute(&mut conn)
        .await?;
    let url = format!(
        "postgres://galadril_app:vision_contract@{}:{}/galadril_dev",
        db.get_host().await?,
        options.get_port()
    );
    let ledger = PostgresExecutionLedger::connect(
        &url,
        NonZeroU32::new(2).ok_or(Refused)?,
        LeaseDuration::new(Duration::from_secs(60))?,
    )
    .await?;
    let retired = claim(&ledger, 1).await?;
    let mut tx = tenant(&mut conn, "tenant0").await?;
    let expired = sqlx::query(
        "UPDATE public.pipeline_executions SET lease_expires_at = clock_timestamp()
            WHERE idempotency_key=$1",
    ).bind(retired.command().idempotency_key()).execute(&mut *tx).await?;
    ensure!(expired.rows_affected() == 1);
    tx.commit().await?;
    let lease = claim(&ledger, 1).await?;
    let other = claim(&ledger, 3).await?;
    let first = command(&old, lease.command(), Head::GENESIS)?;
    let host = Host {
        deny: Cell::new(None),
        refused: Cell::new(None),
    };
    let study = Study::bind(&host, &old, &first, lease.command(), CACHE)?;
    ensure!(Study::bind(&host, &old, &first, other.command(), CACHE).is_err());
    ensure!(
        Study::bind(&host, &old, &first, lease.command(), [8; 32]).is_err()
    );
    let at = study.record(connect(&options).await?).await?;
    let candidate = old.candidate(at);
    ensure!(
        study
            .activate(connect(&options).await?, &retired, &candidate)
            .await
            .is_err()
    );
    marker(&mut conn, &lease, None).await?;
    ensure!(
        study
            .activate(connect(&options).await?, &other, &candidate)
            .await
            .is_err()
    );
    for stage in [Stage::Proof, Stage::Published, Stage::Commit] {
        host.deny.set(Some(stage));
        ensure!(
            study
                .activate(connect(&options).await?, &lease, &candidate)
                .await
                .is_err()
        );
        ensure!(host.refused.take() == Some(stage));
        host.deny.set(None);
        marker(&mut conn, &lease, None).await?;
        ensure!(study.record(connect(&options).await?).await? == at);
    }

    let head = study
        .activate(connect(&options).await?, &lease, &candidate)
        .await?;
    marker(&mut conn, &lease, Some(head)).await?;
    ensure!(ledger.effect_result(&lease).await.is_err());
    ensure!(ledger.prepared_completion(
        &lease, &StagingAdmission::parse("approved")?,
    ).await.is_err());
    ensure!(ledger.claim_execution(lease.command()).await.is_err());
    ensure!(ledger.effect_result(&other).await?.is_none());
    ensure!(
        study
            .activate(connect(&options).await?, &lease, &candidate)
            .await
            .is_err()
    );
    let recovered = study.current(connect(&options).await?, head).await?;
    ensure!(recovered.result == candidate && recovered.head == head);
    boundary::verify(&host, &old, &new, &first, recovered)?;
    // A replacement token may reclaim the same attempt. An incremented
    // broker attempt cannot inherit an already committed causal effect.
    let original = lease.command();
    let later = ExecutionCommand::new(
        original.publication().clone(),
        original.command_id(),
        original.correlation_id(),
        original.step(),
        1,
    )?
    .with_sink_scope("approved", &serde_json::Map::new())?;
    let changed = Study::bind(&host, &old, &first, &later, CACHE)?;
    ensure!(
        changed
            .current(connect(&options).await?, head)
            .await
            .is_err()
    );
    host.deny.set(Some(Stage::Commit));
    ensure!(study.current(connect(&options).await?, head).await.is_err());
    host.deny.set(None);
    let second = command(&new, other.command(), head)?;
    let update = Study::bind(&host, &new, &second, other.command(), CACHE)?;
    let at = update.record(connect(&options).await?).await?;
    ensure!(study.current(connect(&options).await?, head).await.is_err());
    // A later input survives without its obligation in the disposable
    // domain. No coupled result may commit until custody is reconciled.
    let mut tx = tenant(&mut conn, "tenant0").await?;
    sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
        .execute(&mut *tx)
        .await?;
    let damage = sqlx::query(
        "INSERT INTO eskg.journal
         SELECT tenant, domain_key, 4, actor, 'unpaired', 'unpaired',
                envelope, digest, recorded_at, recording
         FROM eskg.journal WHERE position=2",
    )
    .execute(&mut *tx)
    .await?;
    ensure!(damage.rows_affected() == 1);
    tx.commit().await?;
    ensure!(
        update
            .activate(connect(&options).await?, &other, &new.candidate(at))
            .await
            .is_err(),
        "published a study before an unresolved journal successor"
    );
    marker(&mut conn, &other, None).await?;
    ensure!(update.record(connect(&options).await?).await.is_err());
    let mut tx = tenant(&mut conn, "tenant0").await?;
    sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
        .execute(&mut *tx)
        .await?;
    let restored = sqlx::query(
        "DELETE FROM eskg.journal WHERE position=4 AND request_key='unpaired'",
    )
    .execute(&mut *tx)
    .await?;
    ensure!(restored.rows_affected() == 1);
    tx.commit().await?;
    ensure!(update.record(connect(&options).await?).await? == at);
    let next = update
        .activate(connect(&options).await?, &other, &new.candidate(at))
        .await?;
    ensure!(next.position == head.position + 1);
    marker(&mut conn, &other, Some(next)).await?;
    ensure!(study.current(connect(&options).await?, head).await.is_err());
    ensure!(
        update.current(connect(&options).await?, next).await?.head == next
    );

    let mut tx = tenant(&mut conn, "tenant0").await?;
    sqlx::query("SELECT set_config('app.eskg_domain','foreign',true)")
        .execute(&mut *tx)
        .await?;
    let rows: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM public.pipeline_executions WHERE idempotency_key=$1",
    ).bind(other.command().idempotency_key()).fetch_one(&mut *tx).await?;
    ensure!(rows == 0);
    sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
        .execute(&mut *tx)
        .await?;
    let scope = StudyExecution::new(other.command(), CACHE)?;
    ensure!(scope.verify(&mut tx, &head.digest).await.is_err());
    scope.verify(&mut tx, &next.digest).await?;
    tx.commit().await?;
    for sql in [
        "UPDATE public.pipeline_executions SET study_anchor=sha256(study_anchor) WHERE idempotency_key=$1",
        "UPDATE public.pipeline_executions SET study_domain=NULL,study_anchor=NULL WHERE idempotency_key=$1",
        "DELETE FROM public.pipeline_executions WHERE idempotency_key=$1",
    ] {
        let mut tx = tenant(&mut conn, "tenant0").await?;
        sqlx::query("SELECT set_config('app.eskg_domain','oats',true)")
            .execute(&mut *tx)
            .await?;
        let failure = sqlx::query(sql)
            .bind(other.command().idempotency_key())
            .execute(&mut *tx)
            .await
            .err()
            .ok_or(Refused)?;
        let error = failure.as_database_error().ok_or(Refused)?;
        ensure!(error.code().as_deref() == Some("23514"));
        tx.rollback().await?;
    }
    ensure!(ledger.effect_result(&other).await.is_err());
    ledger.close().await;
    drop(conn);
    let options = crash_and_reopen(&db).await?;
    let mut conn = connect(&options).await?;
    marker(&mut conn, &lease, Some(head)).await?;
    marker(&mut conn, &other, Some(next)).await?;
    ensure!(study.current(connect(&options).await?, head).await.is_err());
    let reopened = update.current(connect(&options).await?, next).await?;
    ensure!(reopened.head == next && reopened.result == new.candidate(at));
    ensure!(
        update
            .activate(connect(&options).await?, &other, &new.candidate(at))
            .await
            .is_err()
    );
    println!(
        "COUPLED_STUDY revisions=2 expired_leases=1 rollbacks=3 denied_rewrites=3 wal_restarts=1"
    );
    Ok(())
}
