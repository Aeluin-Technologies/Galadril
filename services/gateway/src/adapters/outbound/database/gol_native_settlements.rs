//! Tenant-scoped durable native broker permits.

use anyhow::Result;

use super::connection::Database;
use crate::application::ports::gol_native_settlements::{
    NATIVE_PENDING_SECONDS, NativePermitReservation, NativeSettlement,
    NativeSettlements,
};

pub(crate) struct PgNativeSettlements(Database);

impl PgNativeSettlements {
    pub(crate) fn new(database: Database) -> Self {
        Self(database)
    }
}

#[async_trait::async_trait]
impl NativeSettlements for PgNativeSettlements {
    async fn reserve(
        &self,
        permit: NativePermitReservation<'_>,
    ) -> Result<bool> {
        let mut tx = self.0.tenant(permit.tenant).await?;
        let occupied = sqlx::query(
            "WITH expired AS (
                 SELECT command_id, attempt FROM gol_native_settlements
                 WHERE tenant_id = $1 AND signed_receipt IS NOT NULL
                   AND expires_at <= clock_timestamp()
                   AND (command_id, attempt) <> ($2, $3)
                 ORDER BY expires_at LIMIT 16 FOR UPDATE SKIP LOCKED
             ), pruned AS (
                 UPDATE gol_native_settlements AS entry SET signed_receipt = NULL
                 FROM expired WHERE entry.tenant_id = $1
                   AND (entry.command_id, entry.attempt) = (expired.command_id, expired.attempt)
             )
             INSERT INTO gol_native_settlements (
                tenant_id, command_id, attempt, command_proof_hash,
                request_hash, disposition, expires_at, signed_receipt
             ) VALUES ($1, $2, $3, $4, $5, 'pending',
                       clock_timestamp() + make_interval(secs => $7), $6)
             ON CONFLICT (tenant_id, command_id, attempt) DO UPDATE
             SET request_hash = EXCLUDED.request_hash,
                 disposition = 'pending', expires_at = EXCLUDED.expires_at,
                 signed_receipt = EXCLUDED.signed_receipt
             WHERE gol_native_settlements.disposition = 'rejected'
               AND gol_native_settlements.command_proof_hash = EXCLUDED.command_proof_hash
               AND gol_native_settlements.request_hash <> EXCLUDED.request_hash",
        )
        .bind(permit.tenant)
        .bind(permit.command.hyphenated().to_string())
        .bind(i64::from(permit.attempt))
        .bind(permit.command_proof_hash.as_slice())
        .bind(permit.request_hash.as_slice())
        .bind(permit.authorization)
        .bind(f64::from(NATIVE_PENDING_SECONDS))
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(occupied.rows_affected() == 1)
    }

    async fn complete(
        &self,
        tenant: &str,
        request_hash: [u8; 32],
        succeeded: bool,
    ) -> Result<NativeSettlement> {
        let mut tx = self.0.tenant(tenant).await?;
        let state: Option<String> = sqlx::query_scalar(
            "SELECT disposition FROM gol_native_settlements
             WHERE tenant_id = $1 AND request_hash = $2 FOR UPDATE",
        )
        .bind(tenant)
        .bind(request_hash.as_slice())
        .fetch_optional(&mut *tx)
        .await?;

        let outcome = match (state.as_deref(), succeeded) {
            (Some("pending"), true) => sqlx::query_scalar(
                "UPDATE gol_native_settlements
                 SET disposition = 'confirmed', expires_at = clock_timestamp() + INTERVAL '60 seconds'
                 WHERE tenant_id = $1 AND request_hash = $2
                   AND signed_receipt IS NOT NULL AND expires_at > clock_timestamp()
                 RETURNING signed_receipt",
            )
            .bind(tenant)
            .bind(request_hash.as_slice())
            .fetch_optional(&mut *tx)
            .await?
            .map_or(NativeSettlement::Denied, NativeSettlement::Confirmed),
            (Some("confirmed"), true) => sqlx::query_scalar(
                "SELECT signed_receipt FROM gol_native_settlements
                 WHERE tenant_id = $1 AND request_hash = $2
                   AND signed_receipt IS NOT NULL AND expires_at > clock_timestamp()",
            )
            .bind(tenant)
            .bind(request_hash.as_slice())
            .fetch_optional(&mut *tx)
            .await?
            .map_or(NativeSettlement::Denied, NativeSettlement::Confirmed),
            (Some("pending"), false) => {
                let update = sqlx::query(
                    "UPDATE gol_native_settlements
                     SET disposition = 'rejected', signed_receipt = NULL
                     WHERE tenant_id = $1 AND request_hash = $2
                       AND expires_at > clock_timestamp()",
                )
                .bind(tenant)
                .bind(request_hash.as_slice())
                .execute(&mut *tx)
                .await?;
                if update.rows_affected() == 1 {
                    NativeSettlement::Rejected
                } else {
                    NativeSettlement::Denied
                }
            },
            _ => NativeSettlement::Denied,
        };
        tx.commit().await?;
        Ok(outcome)
    }
}
