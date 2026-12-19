//! Only the authenticated worker that obtained a receipt can claim it once.
use anyhow::{Result, ensure};
use galadril_registry::domain::models::ModelExecution;
use serde_json::Value;

use super::connection::Database;
use crate::application::ports::models::{ModelExecutions, Usage, Workload};

pub(crate) struct PgModelExecutions(pub Database);

#[async_trait::async_trait]
impl ModelExecutions for PgModelExecutions {
    async fn reserve(
        &self,
        execution: &ModelExecution,
        workload: Workload,
    ) -> Result<()> {
        let mut tx = self.0.tenant(&execution.tenant).await?;
        sqlx::query("INSERT INTO model_executions (tenant_id,execution_id,workload,admission) VALUES($1,$2,$3,$4)")
            .bind(&execution.tenant).bind(&execution.execution_id).bind(workload.label())
            .bind(serde_json::to_value(execution)?).execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(())
    }

    async fn claim(
        &self,
        execution: &ModelExecution,
        workload: Workload,
        effective: &ModelExecution,
        parameters: &crate::domain::models::ExecutionParameters,
    ) -> Result<()> {
        let mut tx = self.0.tenant(&execution.tenant).await?;
        let updated=sqlx::query(
            "UPDATE model_executions SET effective=$5, parameters=$6, started_at=clock_timestamp()
             WHERE tenant_id=$1 AND execution_id=$2 AND workload=$3 AND admission=$4
             AND started_at IS NULL AND admitted_at>clock_timestamp()-interval '5 minutes'")
            .bind(&execution.tenant).bind(&execution.execution_id).bind(workload.label())
            .bind(serde_json::to_value(execution)?).bind(serde_json::to_value(effective)?).bind(serde_json::to_value(parameters)?)
            .execute(&mut *tx).await?;
        ensure!(updated.rows_affected() == 1, "Execution unavailable");
        tx.commit().await?;
        Ok(())
    }

    async fn finish(
        &self,
        execution: &ModelExecution,
        usage: Option<&Usage>,
    ) -> Result<()> {
        let mut tx = self.0.tenant(&execution.tenant).await?;
        let updated=sqlx::query(
            "UPDATE model_executions SET finished_at=clock_timestamp(), succeeded=$3, tokens=$4, cost=$5::float8, currency=$6
             WHERE tenant_id=$1 AND execution_id=$2 AND started_at IS NOT NULL AND finished_at IS NULL")
            .bind(&execution.tenant).bind(&execution.execution_id).bind(usage.is_some())
            .bind(usage.and_then(|m|m.tokens)).bind(usage.and_then(|m|m.cost))
            .bind(usage.and_then(|m|m.currency.as_deref())).execute(&mut *tx).await?;
        ensure!(
            updated.rows_affected() == 1,
            "Execution completion unavailable"
        );
        tx.commit().await?;
        Ok(())
    }

    async fn usage(&self, tenant: &str) -> Result<Vec<Value>> {
        let mut tx = self.0.tenant(tenant).await?;
        let rows=sqlx::query_scalar(
            "SELECT to_jsonb(summary) FROM (
               SELECT effective->>'provider' provider, effective->>'model' model,
                      effective->>'capability' capability, effective->>'origin' origin,
                      count(*) requests, sum(tokens) tokens, sum(cost) cost, currency,
                      count(*) FILTER(WHERE succeeded=false OR (succeeded IS NULL AND started_at<now()-interval '5 minutes')) errors,
                      coalesce(avg(extract(epoch FROM finished_at-started_at)*1000),0) latency_ms
               FROM model_executions
               WHERE tenant_id=$1 AND started_at>=now()-interval '30 days'
               GROUP BY 1,2,3,4,currency ORDER BY requests DESC,1,2,3,4,currency LIMIT 100
             ) summary").bind(tenant).fetch_all(&mut *tx).await?;
        tx.commit().await?;
        Ok(rows)
    }
}
