//! PostgreSQL tests for ledger fencing, tenant isolation and restart replay.

use std::num::NonZeroU32;
use std::time::Duration;

use galadril_telemetry::contract::{ErrorCode, VisionPhase};
use galadril_vision::execution_repository::IdentityResolution;
use galadril_vision::ledger::{
    Claim, ExecutionCommand, ExecutionDiagnostic, ExecutionLease,
    ExecutionLedger, FailureDisposition, LeaseDuration, LedgerError,
    ResultWire,
};
use galadril_vision::ledger_postgres::{
    EXECUTION_SCHEMA_SQL, IDENTITY_OWNERSHIP_SCHEMA_SQL,
    PostgresExecutionLedger, PostgresLedgerStartupError,
};
use galadril_vision::publication::PublicationId;
use galadril_vision::{ResultCheckpoint, StagingAdmission};
use serde_json::{Map, Value, json};
use sqlx::{PgPool, Postgres as Database, Transaction};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt as _;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use uuid::Uuid;

const CHECKPOINT: &str = "opaque-fixture-checkpoint";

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
    sqlx::raw_sql(IDENTITY_OWNERSHIP_SCHEMA_SQL)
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
        Err(PostgresLedgerStartupError::UnsafeDatabaseRole)
    ));
    sqlx::query(
        "ALTER TABLE public.pipeline_executions
         DROP COLUMN prepared_native_authorization",
    )
    .execute(&migration)
    .await?;
    assert!(matches!(
        PostgresExecutionLedger::connect(&app_url, pool_size, lease_duration)
            .await,
        Err(PostgresLedgerStartupError::NativeRecoverySchemaUnprovisioned)
    ));
    sqlx::raw_sql(EXECUTION_SCHEMA_SQL)
        .execute(&migration)
        .await?;
    let ledger =
        PostgresExecutionLedger::connect(&app_url, pool_size, lease_duration)
            .await?;
    let tenant = "tenant";
    let command = command_for(tenant, 0)?;
    let (left, right) = tokio::join!(
        ledger.claim_execution(&command),
        ledger.claim_execution(&command)
    );
    let retired = match (left?, right?) {
        (Claim::Acquired(lease), Claim::InProgress) |
        (Claim::InProgress, Claim::Acquired(lease)) => lease,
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
    let Claim::Acquired(reclaimed) = ledger.claim_execution(&command).await?
    else {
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
        ledger
            .complete(
                retired,
                &ResultWire::new(&result(&command))?,
                &ResultCheckpoint::parse(CHECKPOINT.to_owned())?
            )
            .await,
        Err(LedgerError::LeaseLost)
    ));
    let foreign = command_for("foreign", 0)?;
    let Claim::Acquired(foreign_lease) =
        ledger.claim_execution(&foreign).await?
    else {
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
    let wire = ResultWire::new(&completed)?;
    ledger
        .complete(
            reclaimed,
            &wire,
            &ResultCheckpoint::parse(CHECKPOINT.to_owned())?,
        )
        .await?;
    ledger.close().await;
    let restarted =
        PostgresExecutionLedger::connect(&app_url, pool_size, lease_duration)
            .await?;
    assert!(matches!(
        restarted.claim_execution(&command).await?,
        Claim::Completed(cached) if cached.wire().decode()? == completed && cached.checkpoint() == Some(CHECKPOINT)
    ));

    let diagnostic = ExecutionDiagnostic::new(
        ErrorCode::Unavailable,
        VisionPhase::Dispatch,
    );
    restarted
        .fail(foreign_lease, diagnostic, FailureDisposition::Retry)
        .await?;
    assert!(matches!(
        restarted.claim_execution(&foreign).await?,
        Claim::Failed(failure) if failure.next_attempt() == Some(1)
    ));
    assert!(matches!(
        restarted.claim_execution(&command_for("foreign", 2)?).await,
        Err(LedgerError::InvalidAttempt)
    ));
    let Claim::Acquired(retry) = restarted
        .claim_execution(&command_for("foreign", 1)?)
        .await?
    else {
        return Err("expected the next admitted attempt to acquire".into());
    };
    restarted
        .fail(retry, diagnostic, FailureDisposition::Terminal)
        .await?;
    assert!(matches!(
        restarted.claim_execution(&foreign).await?,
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
    .bind(format!("{}:{}:{}", legacy.command_id(), legacy.execution_identity(), legacy.step()))
    .bind(legacy.command_id().to_string())
    .bind(legacy.correlation_id().to_string())
    .bind(legacy.publication().execution_identity())
    .execute(&admin)
    .await?;
    assert!(matches!(
        restarted.claim_execution(&legacy).await,
        Err(LedgerError::ScopeConflict)
    ));
    verify_sink_crash_recovery(&admin, &restarted).await?;
    verify_numeric_wire_recovery(&admin, &restarted).await?;
    verify_completed_lookup(&restarted).await?;
    verify_prepared_completion(&admin, &restarted).await?;
    verify_native_preparation_is_isolated(&admin, &restarted).await?;
    verify_identity_startup_contract(&migration, &restarted).await?;
    verify_identity_crash_recovery(&admin, &restarted).await?;
    verify_committed_causal_failure(&admin, &restarted).await?;
    Ok(())
}

async fn verify_native_preparation_is_isolated(
    admin: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    let command = command_for("native-preparation", 0)?;
    let Claim::Acquired(lease) = ledger.claim_execution(&command).await?
    else {
        return Err("preparation fixture needs an active lease".into());
    };
    let wire = ResultWire::new(&result(&command))?;
    sqlx::query(
        "UPDATE public.pipeline_executions
         SET prepared_result_wire = $3, prepared_admission_sha256 = $4,
             prepared_native_input_sha256 = $5, prepared_native_capability = 'forward'
         WHERE tenant_id = $1 AND idempotency_key = $2",
    )
    .bind(command.publication().tenant_id())
    .bind(command.idempotency_key())
    .bind(wire.as_str())
    .bind([0_u8; 32].as_slice())
    .bind([7_u8; 32].as_slice())
    .execute(admin)
    .await?;

    let conflict = sqlx::query(
        "UPDATE public.pipeline_executions SET sink_effect_committed = TRUE
         WHERE tenant_id = $1 AND idempotency_key = $2",
    )
    .bind(command.publication().tenant_id())
    .bind(command.idempotency_key())
    .execute(admin)
    .await;
    assert!(conflict.is_err());
    assert!(ledger.lookup_completed(&command).await?.is_none());
    assert!(matches!(
        ledger
            .complete(
                lease,
                &wire,
                &ResultCheckpoint::parse(CHECKPOINT.to_owned())?
            )
            .await,
        Err(LedgerError::ScopeConflict)
    ));
    Ok(())
}

async fn verify_committed_causal_failure(
    admin: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    let diagnostic =
        ExecutionDiagnostic::new(ErrorCode::Internal, VisionPhase::Execute);
    for (tenant, journal, terminal) in [
        (
            "causal-failed",
            json!({"status":"failed","cache_key":"a".repeat(64)}),
            true,
        ),
        (
            "causal-succeeded",
            json!({"status":"success","cache_key":"a".repeat(64)}),
            false,
        ),
        (
            "causal-malformed",
            json!({"status":"failed","cache_key":"unproved"}),
            false,
        ),
    ] {
        let command = command_for(tenant, 0)?
            .with_sink_scope("admission", &Map::new())?;
        let Claim::Acquired(lease) = ledger.claim_execution(&command).await?
        else {
            return Err("causal fixture requires one active lease".into());
        };
        let mut transaction = ledger.effect_transaction(&lease).await?;
        assert!(begin_sink_effect(&mut transaction, &lease).await?);
        assert!(
            record_effect_result(&mut transaction, &lease, &journal).await?
        );
        transaction.commit().await?;

        let result = ledger.fail_committed_causal(lease, diagnostic).await;
        if terminal {
            result?;
            assert!(matches!(
                ledger.claim_execution(&command).await?,
                Claim::Failed(failure)
                    if failure.next_attempt().is_none()
                    && failure.diagnostic() == &diagnostic.wire_value()
            ));
        } else {
            assert!(matches!(result, Err(LedgerError::InvalidState)));
            assert!(matches!(
                ledger.claim_execution(&command).await?,
                Claim::InProgress
            ));
        }

        let persisted: Value = sqlx::query_scalar(
            "SELECT effect_result FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(tenant)
        .fetch_one(admin)
        .await?;
        assert_eq!(persisted, journal);
    }

    Ok(())
}

async fn verify_prepared_completion(
    admin: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    let command = command_for("prepared", 0)?;
    let Claim::Acquired(retired) = ledger.claim_execution(&command).await?
    else {
        return Err("prepare requires a fresh lease".into());
    };
    let wire = ResultWire::new(&result(&command))?;
    assert!(
        ledger
            .prepared_completion(&retired, &StagingAdmission::parse("handle")?)
            .await?
            .is_none()
    );
    ledger
        .stage_completion(&retired, &wire, &StagingAdmission::parse("handle")?)
        .await?;
    ledger
        .stage_completion(&retired, &wire, &StagingAdmission::parse("handle")?)
        .await?;
    assert!(ledger.lookup_completed(&command).await?.is_none());

    sqlx::query(
        "UPDATE public.pipeline_executions
         SET lease_expires_at = pg_catalog.clock_timestamp() - INTERVAL '1 second'
         WHERE tenant_id = 'prepared' AND idempotency_key = $1",
    )
    .bind(command.idempotency_key())
    .execute(admin)
    .await?;
    assert!(matches!(
        ledger
            .prepared_completion(&retired, &StagingAdmission::parse("handle")?)
            .await,
        Err(LedgerError::LeaseLost)
    ));
    let Claim::Acquired(reclaimed) = ledger.claim_execution(&command).await?
    else {
        return Err("prepare recovery requires a new lease".into());
    };
    assert!(matches!(
        ledger
            .prepared_completion(
                &reclaimed,
                &StagingAdmission::parse("rotated handle")?
            )
            .await,
        Err(LedgerError::ScopeConflict)
    ));
    let saved = ledger
        .prepared_completion(&reclaimed, &StagingAdmission::parse("handle")?)
        .await?
        .ok_or("prepared result is absent after reclaim")?;
    assert_eq!(saved.digest(), wire.digest());
    ledger
        .complete(
            reclaimed,
            &saved,
            &ResultCheckpoint::parse(CHECKPOINT.to_owned())?,
        )
        .await?;
    assert!(ledger.lookup_completed(&command).await?.is_some());
    Ok(())
}

async fn verify_numeric_wire_recovery(
    admin: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    for (tenant, scalar, expects_float) in
        [("wire-float", "1e0", true), ("wire-integer", "1", false)]
    {
        let command = command_for(tenant, 0)?;
        let Claim::Acquired(lease) = ledger.claim_execution(&command).await?
        else {
            return Err("result requires a fresh lease".into());
        };
        let mut completed = result(&command);
        let output = completed
            .get_mut("output")
            .and_then(Value::as_object_mut)
            .ok_or("missing output fixture")?;
        output.insert("metadata".to_owned(), serde_json::from_str(scalar)?);

        let wire = ResultWire::new(&completed)?;
        ledger
            .complete(
                lease,
                &wire,
                &ResultCheckpoint::parse(CHECKPOINT.to_owned())?,
            )
            .await?;
        let Claim::Completed(replayed) =
            ledger.claim_execution(&command).await?
        else {
            return Err("completed result should replay".into());
        };
        assert_eq!(replayed.wire().digest(), wire.digest());
        assert_eq!(replayed.checkpoint(), Some(CHECKPOINT));
        let replayed = replayed.wire().decode()?;
        assert_eq!(replayed, completed);
        assert_eq!(
            metadata_number(&replayed)?
                .as_str()
                .contains(['.', 'e', 'E']),
            expects_float,
        );

        let audit: Value = sqlx::query_scalar(
            "SELECT result FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(tenant)
        .fetch_one(admin)
        .await?;
        assert_eq!(metadata_number(&audit)?.as_i64(), Some(1));

        let invalid = sqlx::query(
            "UPDATE public.pipeline_executions SET result_wire = '{'
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(tenant)
        .execute(admin)
        .await;
        assert!(invalid.is_err());

        sqlx::query(
            "UPDATE public.pipeline_executions SET result_wire = NULL, result_checkpoint = NULL
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(tenant)
        .execute(admin)
        .await?;
        assert!(matches!(
            ledger.claim_execution(&command).await?,
            Claim::Completed(legacy) if legacy.wire().decode()? == audit && legacy.checkpoint().is_none()
        ));
    }

    Ok(())
}

async fn verify_completed_lookup(
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    let payload = Map::new();
    let command = command_for("lookup", 0)?;
    let read = command.clone().with_sink_lookup_payload(&payload)?;
    assert!(ledger.lookup_completed(&read).await?.is_none());
    assert!(matches!(
        ledger.claim_execution(&read).await,
        Err(LedgerError::InvalidCommand)
    ));

    let claim = command.clone().with_sink_scope("old handle", &payload)?;
    let Claim::Acquired(lease) = ledger.claim_execution(&claim).await? else {
        return Err("read-only lookup must not claim work".into());
    };
    assert!(ledger.lookup_completed(&read).await?.is_none());
    let wire = ResultWire::new(&result(&command))?;
    ledger
        .complete(
            lease,
            &wire,
            &ResultCheckpoint::parse(CHECKPOINT.to_owned())?,
        )
        .await?;

    let cached = ledger
        .lookup_completed(&read)
        .await?
        .ok_or("replay must survive the old handle")?;
    assert_eq!(cached.wire().digest(), wire.digest());
    assert_eq!(cached.checkpoint(), Some(CHECKPOINT));
    let other_payload = Map::from_iter([("altered".to_owned(), json!(true))]);
    let other = command.clone().with_sink_lookup_payload(&other_payload)?;
    assert!(ledger.lookup_completed(&other).await?.is_none());
    assert!(ledger.lookup_completed(&command).await?.is_none());
    Ok(())
}

fn metadata_number(
    value: &Value,
) -> Result<&serde_json::Number, &'static str> {
    value
        .get("output")
        .and_then(|output| output.get("metadata"))
        .and_then(Value::as_number)
        .ok_or("missing numeric metadata")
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
    let Claim::Acquired(first) = ledger.claim_execution(&command).await?
    else {
        return Err("sink command should start with a fresh claim".into());
    };
    assert!(!first.sink_effect_was_committed());

    let mut rolled_back = ledger.effect_transaction(&first).await?;
    assert!(begin_sink_effect(&mut rolled_back, &first).await?);
    let receipt = json!({"status":"success","cache_key":"a".repeat(64)});
    assert!(record_effect_result(&mut rolled_back, &first, &receipt).await?);
    rolled_back.rollback().await?;
    assert!(!ledger.sink_effect_committed(&first).await?);
    assert!(ledger.effect_result(&first).await?.is_none());

    let mut effect = ledger.effect_transaction(&first).await?;
    assert!(begin_sink_effect(&mut effect, &first).await?);
    assert!(!begin_sink_effect(&mut effect, &first).await?);
    assert!(record_effect_result(&mut effect, &first, &receipt).await?);
    assert!(!record_effect_result(&mut effect, &first, &receipt).await?);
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
        ledger.claim_execution(&different_admission).await,
        Err(LedgerError::ScopeConflict)
    ));
    assert!(matches!(
        ledger.claim_execution(&different_payload).await,
        Err(LedgerError::ScopeConflict)
    ));
    let Claim::Acquired(recovered) = ledger.claim_execution(&command).await?
    else {
        return Err("should reacquire after the worker reply is lost".into());
    };
    assert!(recovered.sink_effect_was_committed());
    assert_eq!(
        ledger.effect_result(&recovered).await?.map(Value::Object),
        Some(receipt)
    );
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

async fn verify_identity_startup_contract(
    migration: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    assert!(matches!(
        ledger.verify_identity_ownership_schema().await,
        Err(PostgresLedgerStartupError::IdentitySchemaUnprovisioned)
    ));
    sqlx::raw_sql(
        r#"
        CREATE TABLE public.identity_prototypes (
            tenant_id VARCHAR NOT NULL, entity_id VARCHAR NOT NULL,
            modality VARCHAR NOT NULL, licorne_identity_id BIGINT NOT NULL,
            observation_key VARCHAR NOT NULL, embedding FLOAT8[] NOT NULL,
            PRIMARY KEY (tenant_id, entity_id)
        );
        ALTER TABLE public.identity_prototypes ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.identity_prototypes FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON public.identity_prototypes FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
            WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
        "#,
    )
    .execute(migration)
    .await?;
    sqlx::raw_sql(include_str!(
        "../../src/galadril_vision/connectors/postgres/sql/003_identity_provenance.sql"
    ))
    .execute(migration)
    .await?;
    assert!(matches!(
        ledger.verify_identity_ownership_schema().await,
        Err(PostgresLedgerStartupError::IdentitySchemaUnprovisioned)
    ));
    sqlx::raw_sql(include_str!(
        "../../src/galadril_vision/connectors/postgres/sql/004_identity_prototype_revision.sql"
    ))
    .execute(migration)
    .await?;
    ledger.verify_identity_ownership_schema().await?;

    sqlx::raw_sql(
        "ALTER TABLE public.identity_prototypes
             DISABLE TRIGGER identity_prototype_revision",
    )
    .execute(migration)
    .await?;
    assert!(matches!(
        ledger.verify_identity_ownership_schema().await,
        Err(PostgresLedgerStartupError::IdentitySchemaUnprovisioned)
    ));
    sqlx::raw_sql(
        "ALTER TABLE public.identity_prototypes
             ENABLE TRIGGER identity_prototype_revision;
         CREATE POLICY unexpected_permissive ON public.identity_prototypes
             USING (true);",
    )
    .execute(migration)
    .await?;
    assert!(matches!(
        ledger.verify_identity_ownership_schema().await,
        Err(PostgresLedgerStartupError::IdentitySchemaUnprovisioned)
    ));

    Ok(())
}

async fn verify_identity_crash_recovery(
    admin: &PgPool,
    ledger: &PostgresExecutionLedger,
) -> Result<(), Box<dyn std::error::Error>> {
    let source: Map<String, Value> = serde_json::from_str(
        r#"{"record":{"spatial":{"latitude":0.000000001}},"data":[1.0,0.0]}"#,
    )?;
    let command = command_for("identity", 0)?
        .with_sink_scope("identity-admission", &source)?;
    let Claim::Acquired(first) = ledger.claim_execution(&command).await?
    else {
        return Err("identity requires a fresh lease".into());
    };
    assert!(ledger.identity_output(&first).await?.is_none());

    let mut owned = ledger.effect_transaction(&first).await?;
    let entered: bool = sqlx::query_scalar(
        "SELECT public.vision_enter_identity_work(
             idempotency_key, lease_token, tenant_id, publication_revision,
             attempt, sink_admission_sha256
         )
         FROM public.pipeline_executions
         WHERE idempotency_key = $1 AND tenant_id = $2",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .fetch_one(&mut *owned)
    .await?;
    assert!(entered);

    let wire = r#"{"data":[{"resolution_probability":0.000099999999999}]}"#;
    let committed: bool = sqlx::query_scalar(
        "SELECT public.vision_finish_identity_work(
             idempotency_key, lease_token, tenant_id, publication_revision,
             attempt, sink_admission_sha256, $3
         )
         FROM public.pipeline_executions
         WHERE idempotency_key = $1 AND tenant_id = $2",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .bind(wire)
    .fetch_one(&mut *owned)
    .await?;
    assert!(committed);
    owned.commit().await?;

    sqlx::query(
        "UPDATE public.pipeline_executions
         SET lease_expires_at = pg_catalog.clock_timestamp() - INTERVAL '1 second'
         WHERE tenant_id = 'identity' AND idempotency_key = $1",
    )
    .bind(command.idempotency_key())
    .execute(admin)
    .await?;
    assert!(matches!(
        ledger.identity_output(&first).await,
        Err(LedgerError::LeaseLost)
    ));
    let different_admission = command_for("identity", 0)?
        .with_sink_scope("different-admission", &source)?;
    assert!(matches!(
        ledger.claim_execution(&different_admission).await,
        Err(LedgerError::ScopeConflict)
    ));
    let reencoded_source: Map<String, Value> = serde_json::from_str(
        r#"{"record":{"spatial":{"latitude":1e-9}},"data":[1.0,0.0]}"#,
    )?;
    let reencoded_command = command_for("identity", 0)?
        .with_sink_scope("identity-admission", &reencoded_source)?;
    assert!(matches!(
        ledger.claim_execution(&reencoded_command).await,
        Err(LedgerError::ScopeConflict)
    ));
    let Claim::Acquired(recovered) = ledger.claim_execution(&command).await?
    else {
        return Err("a worker crash must preserve the identity output".into());
    };
    assert!(recovered.sink_effect_was_committed());
    assert_eq!(
        ledger.identity_output(&recovered).await?.map(Value::Object),
        Some(serde_json::from_str(wire)?)
    );

    Ok(())
}

async fn record_effect_result(
    transaction: &mut Transaction<'_, Database>,
    lease: &ExecutionLease,
    result: &Value,
) -> Result<bool, sqlx::Error> {
    let command = lease.command();
    sqlx::query_scalar(
        "SELECT public.vision_record_effect_result(
             idempotency_key, lease_token, tenant_id, publication_revision,
             attempt, sink_admission_sha256, $3
         )
         FROM public.pipeline_executions
         WHERE idempotency_key = $1 AND tenant_id = $2",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .bind(result)
    .fetch_one(&mut **transaction)
    .await
}

async fn begin_sink_effect(
    transaction: &mut Transaction<'_, Database>,
    lease: &ExecutionLease,
) -> Result<bool, sqlx::Error> {
    let command = lease.command();
    sqlx::query_scalar(
        "SELECT public.vision_begin_sink_effect(
             idempotency_key, lease_token, tenant_id, publication_revision,
             attempt, sink_admission_sha256
         )
         FROM public.pipeline_executions
         WHERE idempotency_key = $1 AND tenant_id = $2",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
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
