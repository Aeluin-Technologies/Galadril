//! PostgreSQL tests for ledger fencing, tenant isolation and restart replay.

use std::num::NonZeroU32;
use std::time::Duration;

use galadril_telemetry::contract::{ErrorCode, VisionPhase};
use serde_json::{Map, json};
use sqlx::{PgPool, Postgres as Database, Transaction};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt as _;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use uuid::Uuid;

use crate::ledger::{
    Claim, ExecutionCommand, ExecutionDiagnostic, ExecutionLease,
    ExecutionLedger, FailureDisposition, LeaseDuration, LedgerError,
};
use crate::ledger_postgres::{EXECUTION_SCHEMA_SQL, PostgresExecutionLedger};
use crate::publication::PublicationId;

#[tokio::test]
async fn expired_owner_cannot_write_after_same_attempt_reclaim()
-> Result<(), Box<dyn std::error::Error>> {
    let container =
        Postgres::default().with_tag("18.6-alpine").start().await?;
    let host = container.get_host().await?;
    let port = container.get_host_port_ipv4(5432).await?;
    let admin_url =
        format!("postgres://postgres:postgres@{host}:{port}/postgres");
    let app_url =
        format!("postgres://galadril_app:galadril_app@{host}:{port}/postgres");
    let admin = PgPool::connect(&admin_url).await?;
    sqlx::raw_sql(
        "CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS
         PASSWORD 'galadril_app';
         GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;",
    )
    .execute(&admin)
    .await?;
    let migration = PgPool::connect(&app_url).await?;
    sqlx::raw_sql(EXECUTION_SCHEMA_SQL)
        .execute(&migration)
        .await?;
    sqlx::raw_sql(EXECUTION_SCHEMA_SQL)
        .execute(&migration)
        .await?;
    let lease_duration = LeaseDuration::new(Duration::from_secs(60))?;
    let pool_size = NonZeroU32::new(4).ok_or("invalid fixture pool size")?;
    assert!(matches!(
        PostgresExecutionLedger::connect(
            &admin_url,
            pool_size,
            lease_duration
        )
        .await,
        Err(LedgerError::UnsafeDatabaseRole)
    ));
    let ledger =
        PostgresExecutionLedger::connect(&app_url, pool_size, lease_duration)
            .await?;
    let tenant = "tenant";
    let command = command_for(tenant, 0)?;
    let (left, right) =
        tokio::join!(ledger.claim(&command), ledger.claim(&command));
    let retired = match (left?, right?) {
        (Claim::Acquired(lease), Claim::InProgress)
        | (Claim::InProgress, Claim::Acquired(lease)) => lease,
        _ => {
            return Err(
                "expected one live owner across concurrent claims".into()
            );
        },
    };

    sqlx::query(
        "UPDATE public.pipeline_executions
         SET lease_expires_at = pg_catalog.clock_timestamp() - INTERVAL '1 second'
         WHERE tenant_id = $1 AND idempotency_key = $2",
    )
    .bind(tenant)
    .bind(command.idempotency_key())
    .execute(&admin)
    .await?;
    let Claim::Acquired(reclaimed) = ledger.claim(&command).await? else {
        return Err("expected expired command to be reacquired".into());
    };

    assert!(matches!(
        ledger.renew(&retired).await,
        Err(LedgerError::LeaseLost)
    ));
    assert!(matches!(
        ledger.effect_transaction(&retired).await,
        Err(LedgerError::LeaseLost)
    ));
    assert!(matches!(
        ledger.complete(retired, &result(&command)).await,
        Err(LedgerError::LeaseLost)
    ));
    let foreign = command_for("foreign", 0)?;
    let Claim::Acquired(foreign_lease) = ledger.claim(&foreign).await? else {
        return Err("another tenant must own an independent execution".into());
    };
    let mut effect = ledger.effect_transaction(&reclaimed).await?;
    let visible: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM public.pipeline_executions WHERE tenant_id != $1",
    )
    .bind(tenant)
    .fetch_one(&mut *effect)
    .await?;
    assert_eq!(visible, 0);
    effect.commit().await?;

    let completed = result(&command);
    ledger.complete(reclaimed, &completed).await?;
    ledger.close().await;
    let restarted =
        PostgresExecutionLedger::connect(&app_url, pool_size, lease_duration)
            .await?;
    assert!(matches!(
        restarted.claim(&command).await?,
        Claim::Completed(cached) if cached == completed
    ));

    let diagnostic = ExecutionDiagnostic::new(
        ErrorCode::Unavailable,
        VisionPhase::Dispatch,
    );
    restarted
        .fail(foreign_lease, diagnostic, FailureDisposition::Retry)
        .await?;
    assert!(matches!(
        restarted.claim(&foreign).await?,
        Claim::Failed(failure) if failure.next_attempt() == Some(1)
    ));
    assert!(matches!(
        restarted.claim(&command_for("foreign", 2)?).await,
        Err(LedgerError::InvalidAttempt)
    ));
    let Claim::Acquired(retry) =
        restarted.claim(&command_for("foreign", 1)?).await?
    else {
        return Err("expected the next admitted attempt to acquire".into());
    };
    restarted
        .fail(retry, diagnostic, FailureDisposition::Terminal)
        .await?;
    assert!(matches!(
        restarted.claim(&foreign).await?,
        Claim::Failed(failure) if failure.next_attempt().is_none()
    ));

    let legacy = command_for("legacy", 0)?;
    sqlx::query(
        "INSERT INTO public.pipeline_executions (
            idempotency_key, command_id, correlation_id, tenant_id, pipeline, step,
            status, attempt, lease_expires_at
         ) VALUES ($1, $2, $3, 'legacy', $4, 'infer', 'running', 0,
                   pg_catalog.clock_timestamp() - INTERVAL '1 second')",
    )
    .bind(legacy.legacy_key())
    .bind(legacy.command_id().to_string())
    .bind(legacy.correlation_id().to_string())
    .bind(legacy.publication().execution_identity())
    .execute(&admin)
    .await?;
    assert!(matches!(
        restarted.claim(&legacy).await,
        Err(LedgerError::ScopeConflict)
    ));
    verify_sink_crash_recovery(&admin, &restarted).await?;
    Ok(())
}

async fn verify_sink_crash_recovery(
    admin: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    let payload = Map::new();
    let command =
        command_for("sink", 0)?.with_sink_scope("admission", &payload)?;
    let different_admission = command_for("sink", 0)?
        .with_sink_scope("other admission", &payload)?;
    let different_payload = command_for("sink", 0)?.with_sink_scope(
        "admission",
        &Map::from_iter([("record".to_owned(), json!({"altered": true}))]),
    )?;
    let Claim::Acquired(first) = ledger.claim(&command).await? else {
        return Err("sink command should start with a fresh claim".into());
    };
    assert!(!first.sink_effect_was_committed());

    let mut rolled_back = ledger.effect_transaction(&first).await?;
    assert!(begin_sink_effect(&mut rolled_back, &first).await?);
    rolled_back.rollback().await?;
    assert!(!ledger.sink_effect_committed(&first).await?);

    let mut effect = ledger.effect_transaction(&first).await?;
    assert!(begin_sink_effect(&mut effect, &first).await?);
    assert!(!begin_sink_effect(&mut effect, &first).await?);
    effect.commit().await?;
    assert!(ledger.sink_effect_committed(&first).await?);

    sqlx::query(
        "UPDATE public.pipeline_executions
         SET lease_expires_at = pg_catalog.clock_timestamp() - INTERVAL '1 second'
         WHERE tenant_id = 'sink' AND idempotency_key = $1",
    )
    .bind(command.idempotency_key())
    .execute(admin)
    .await?;
    assert!(matches!(
        ledger.claim(&different_admission).await,
        Err(LedgerError::ScopeConflict)
    ));
    assert!(matches!(
        ledger.claim(&different_payload).await,
        Err(LedgerError::ScopeConflict)
    ));
    let Claim::Acquired(recovered) = ledger.claim(&command).await? else {
        return Err("should reacquire after the worker reply is lost".into());
    };
    assert!(recovered.sink_effect_was_committed());
    let mut duplicate = ledger.effect_transaction(&recovered).await?;
    assert!(!begin_sink_effect(&mut duplicate, &recovered).await?);
    duplicate.rollback().await?;

    let diagnostic = ExecutionDiagnostic::new(
        ErrorCode::Unavailable,
        VisionPhase::Dispatch,
    );
    assert!(matches!(
        ledger
            .fail(recovered, diagnostic, FailureDisposition::Retry)
            .await,
        Err(LedgerError::SinkEffectCommitted)
    ));
    Ok(())
}

async fn begin_sink_effect(
    transaction: &mut Transaction<'_, Database>,
    lease: &ExecutionLease,
) -> Result<bool, sqlx::Error> {
    let command = lease.command();
    sqlx::query_scalar(
        "SELECT public.vision_begin_sink_effect($1, $2, $3, $4, $5, $6)",
    )
    .bind(command.idempotency_key())
    .bind(lease.dispatch_token())
    .bind(command.publication().tenant_id())
    .bind(command.publication().revision_id())
    .bind(command.attempt())
    .bind(command.sink_admission_fingerprint())
    .fetch_one(&mut **transaction)
    .await
}

fn command_for(
    tenant: &str,
    attempt: u32,
) -> Result<ExecutionCommand, Box<dyn std::error::Error>> {
    let publication =
        PublicationId::new(tenant, "pipeline", "revision-00000000001")?;
    Ok(ExecutionCommand::new(
        publication,
        Uuid::from_u128(1),
        Uuid::from_u128(2),
        "infer",
        attempt,
    )?)
}

fn result(command: &ExecutionCommand) -> serde_json::Value {
    json!({
        "command_id": command.command_id().to_string(),
        "correlation_id": command.correlation_id().to_string(),
        "tenant_id": command.publication().tenant_id(),
        "pipeline": command.publication().execution_identity(),
        "step": command.step(),
        "status": "completed",
        "attempt": command.attempt(),
        "output": {},
    })
}
