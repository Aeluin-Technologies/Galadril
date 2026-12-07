//! Recovery of the exact result committed with an owned LI-ESKG update.

use serde_json::{Map, Value};
use sqlx::{Postgres, Transaction};

use crate::ledger::{ExecutionCommand, LedgerError};

/// Idempotent identity outcome and ownership schema, installed after the
/// ledger.
pub const IDENTITY_OWNERSHIP_SCHEMA_SQL: &str = include_str!(
    "../../src/galadril_vision/connectors/postgres/sql/007_identity_runtime_fence.sql"
);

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
