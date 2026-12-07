//! Recovery of the exact result committed with an owned LI-ESKG update.

use serde_json::{Map, Value};
use sqlx::{PgPool, Postgres, Transaction};

use crate::ledger::{ExecutionCommand, LedgerError};
use crate::ledger_postgres::PostgresLedgerStartupError;

/// Idempotent identity outcome and ownership schema, installed after the
/// ledger.
pub const IDENTITY_OWNERSHIP_SCHEMA_SQL: &str = include_str!(
    "../../../../../src/galadril_vision/connectors/postgres/sql/007_identity_runtime_fence.sql"
);

const VERIFY_SCHEMA: &str = r#"
    WITH required_tables(table_name) AS (
        VALUES ('public.identity_prototypes'), ('public.identity_execution_outcomes')
    ), protected_tables AS (
        SELECT table_name, c.oid
        FROM required_tables
        JOIN pg_catalog.pg_class AS c ON c.oid = pg_catalog.to_regclass(table_name)
        WHERE c.relrowsecurity AND c.relforcerowsecurity
          AND pg_catalog.row_security_active(c.oid)
          AND pg_catalog.has_table_privilege(c.oid, 'SELECT')
          AND pg_catalog.has_table_privilege(c.oid, 'INSERT')
          AND (
              table_name <> 'public.identity_prototypes'
              OR pg_catalog.has_table_privilege(c.oid, 'UPDATE')
          )
    ), required_functions(function_signature) AS (
        VALUES (
            'public.vision_enter_identity_work(text,uuid,text,text,integer,bytea)'
        ), (
            'public.vision_finish_identity_work(text,uuid,text,text,integer,bytea,text)'
        ), (
            'public.vision_begin_sink_effect(text,uuid,text,text,integer,bytea)'
        )
    )
    SELECT
        2 = (
            SELECT count(*)
            FROM protected_tables AS required
            JOIN pg_catalog.pg_policy AS policy ON policy.polrelid = required.oid
            WHERE policy.polname = 'tenant_isolation' AND policy.polcmd = '*'
              AND policy.polroles = ARRAY[0::OID]
              AND pg_catalog.pg_get_expr(policy.polqual, policy.polrelid) IN (
                  '(tenant_id = NULLIF(current_setting(''app.tenant_id''::text, true), ''''::text))',
                  '((tenant_id)::text = NULLIF(current_setting(''app.tenant_id''::text, true), ''''::text))'
              )
              AND pg_catalog.pg_get_expr(policy.polwithcheck, policy.polrelid) =
                  pg_catalog.pg_get_expr(policy.polqual, policy.polrelid)
              AND NOT EXISTS (
                  SELECT 1
                  FROM pg_catalog.pg_policy AS extra
                  WHERE extra.polrelid = required.oid AND extra.polpermissive
                    AND extra.polname <> 'tenant_isolation'
              )
        )
        AND 3 = (
            SELECT count(*)
            FROM required_functions AS expected
            JOIN pg_catalog.pg_proc AS p
              ON p.oid = pg_catalog.to_regprocedure(expected.function_signature)
            WHERE NOT p.prosecdef AND pg_catalog.has_function_privilege(p.oid, 'EXECUTE')
        )
        AND EXISTS (
            SELECT 1
            FROM pg_catalog.pg_trigger AS t
            WHERE t.tgrelid = pg_catalog.to_regclass('public.identity_prototypes')
              AND t.tgname = 'identity_prototype_revision' AND NOT t.tgisinternal
              AND t.tgenabled IN ('O', 'A')
              -- ROW (1), BEFORE (2), INSERT (4), UPDATE (16).
              AND t.tgtype = 23
              AND t.tgfoid = pg_catalog.to_regprocedure('public.rotate_identity_prototype_revision()')
        )
        AND 3 = (
            SELECT count(*)
            FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid = pg_catalog.to_regclass('public.identity_prototypes')
              AND NOT a.attisdropped
              AND (
                  (a.attname = 'prototype_revision' AND a.attnotnull AND a.atttypid = 'uuid'::REGTYPE)
                  OR (a.attname = 'gol_value' AND a.atttypid = 'jsonb'::REGTYPE)
                  OR (a.attname = 'gol_receipt' AND a.atttypid IN ('text'::REGTYPE, 'varchar'::REGTYPE))
              )
        )
        AND EXISTS (
            SELECT 1 FROM pg_catalog.pg_settings WHERE name = 'transaction_timeout'
        )
"#;

pub(crate) async fn verify_schema(
    pool: &PgPool,
) -> Result<(), PostgresLedgerStartupError> {
    let ready: bool =
        sqlx::query_scalar(VERIFY_SCHEMA).fetch_one(pool).await?;
    if !ready {
        return Err(PostgresLedgerStartupError::IdentitySchemaUnprovisioned);
    }

    Ok(())
}

pub(crate) async fn recover_result(
    transaction: &mut Transaction<'_, Postgres>,
    command: &ExecutionCommand,
) -> Result<Option<Map<String, Value>>, LedgerError> {
    let (Some(admission), Some(payload)) = (
        command.sink_admission_fingerprint(),
        command.sink_payload_fingerprint(),
    ) else {
        return Err(LedgerError::InvalidCommand);
    };

    let (committed, wire): (bool, Option<String>) = sqlx::query_as(
        "SELECT execution.sink_effect_committed, outcome.output_wire
         FROM public.pipeline_executions AS execution
         LEFT JOIN public.identity_execution_outcomes AS outcome
           ON outcome.tenant_id = execution.tenant_id
          AND outcome.execution_key = execution.idempotency_key
          AND outcome.admission_sha256 = execution.sink_admission_sha256
          AND outcome.payload_sha256 = execution.sink_payload_sha256
         WHERE execution.idempotency_key = $1 AND execution.tenant_id = $2
           AND execution.sink_admission_sha256 = $3
           AND execution.sink_payload_sha256 = $4",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .bind(admission)
    .bind(payload)
    .fetch_optional(&mut **transaction)
    .await?
    .ok_or(LedgerError::ScopeConflict)?;

    match (committed, wire) {
        (false, None) => Ok(None),
        (true, Some(wire)) => serde_json::from_str(&wire)
            .map(Some)
            .map_err(|_| LedgerError::InvalidState),
        _ => Err(LedgerError::InvalidState),
    }
}
