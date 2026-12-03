//! RLS applies before the application projects a root-scoped analysis.

use anyhow::Result;
use serde_json::Value;

use super::connection::Database;
use crate::application::ports::causal_store::{CausalRun, CausalStore};

const EXACT_RUN: &str =
    "SELECT cache_key, result_summary FROM public.causal_runs
    WHERE tenant_id=$1 AND cache_key=$2 AND target=$3 AND status='success'";
const LATEST_RUN: &str =
    "SELECT cache_key, result_summary FROM public.causal_runs
    WHERE tenant_id=$1 AND target=$2 AND status='success'
    ORDER BY created_at DESC, cache_key LIMIT 1";

pub struct PgCausalStore {
    database: Database,
}

impl PgCausalStore {
    pub fn new(database: Database) -> Self {
        Self { database }
    }
}

#[async_trait::async_trait]
impl CausalStore for PgCausalStore {
    async fn for_entity(
        &self,
        tenant_id: &str,
        entity_id: &str,
        cache_key: Option<&str>,
    ) -> Result<Option<CausalRun>> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let exists: bool = sqlx::query_scalar(
            "SELECT to_regclass('public.causal_runs') IS NOT NULL",
        )
        .fetch_one(&mut *transaction)
        .await?;
        if !exists {
            transaction.commit().await?;
            return Ok(None);
        }

        let target = format!("entity:{entity_id}");
        let row = if let Some(cache_key) = cache_key {
            sqlx::query_as::<_, (String, Value)>(EXACT_RUN)
                .bind(tenant_id)
                .bind(cache_key)
                .bind(&target)
                .fetch_optional(&mut *transaction)
                .await?
        } else {
            sqlx::query_as::<_, (String, Value)>(LATEST_RUN)
                .bind(tenant_id)
                .bind(&target)
                .fetch_optional(&mut *transaction)
                .await?
        };
        transaction.commit().await?;

        Ok(row.map(|(cache_key, summary)| CausalRun { cache_key, summary }))
    }
}

#[cfg(test)]
mod tests {
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ImageExt as _;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;

    use super::*;

    #[tokio::test]
    async fn causal_lookup_breaks_timestamp_ties_and_preserves_exact_replay()
    -> Result<()> {
        let server = Postgres::default()
            .with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            server.get_host().await?,
            server.get_host_port_ipv4(5432).await?,
        ))
        .await?;
        let store = PgCausalStore::new(database.clone());
        assert!(store.for_entity("tenant_a", "root", None).await?.is_none());

        let mut transaction = database.tenant("tenant_a").await?;
        sqlx::raw_sql(r#"
            CREATE TABLE causal_runs (
                tenant_id text NOT NULL, cache_key text NOT NULL, target text NOT NULL,
                status text NOT NULL, created_at timestamptz NOT NULL, result_summary jsonb NOT NULL,
                PRIMARY KEY (tenant_id, cache_key)
            );
            INSERT INTO causal_runs VALUES
                ('tenant_a','run-b','entity:root','success',to_timestamp(1),'{"marker":"replay"}'),
                ('tenant_a','run-a','entity:root','success',to_timestamp(1),'{"marker":"latest"}'),
                ('tenant_a','run-c','entity:root','failed',to_timestamp(2),'{}'),
                ('tenant_a','run-d','entity:other','success',to_timestamp(3),'{}'),
                ('tenant_b','run-e','entity:root','success',to_timestamp(4),'{}');
            ALTER TABLE causal_runs ENABLE ROW LEVEL SECURITY;
            ALTER TABLE causal_runs FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON causal_runs
                USING (tenant_id = current_setting('app.tenant_id', true));
        "#)
        .execute(&mut *transaction)
        .await?;
        transaction.commit().await?;

        let latest = store.for_entity("tenant_a", "root", None).await?;
        assert!(matches!(latest, Some(run)
            if run.cache_key == "run-a" && run.summary == serde_json::json!({"marker":"latest"})));
        let replay =
            store.for_entity("tenant_a", "root", Some("run-b")).await?;
        assert!(matches!(replay, Some(run)
            if run.cache_key == "run-b" && run.summary == serde_json::json!({"marker":"replay"})));
        for excluded in ["run-c", "run-d", "run-e", "missing"] {
            assert!(
                store
                    .for_entity("tenant_a", "root", Some(excluded))
                    .await?
                    .is_none()
            );
        }
        let mut transaction = database.tenant("tenant_a").await?;
        sqlx::raw_sql(r#"
            CREATE INDEX idx_causal_runs_target ON causal_runs (tenant_id, target, created_at DESC);
            INSERT INTO causal_runs
            SELECT 'tenant_a', 'fixture-' || i,
                   CASE WHEN i % 4 = 0 THEN 'entity:root' ELSE 'entity:other' END,
                   'success', to_timestamp(i / 4 + 10), '{}'
            FROM generate_series(1,8192) i;
            ANALYZE causal_runs;
            SET LOCAL plan_cache_mode = force_generic_plan;
        "#)
        .execute(&mut *transaction)
        .await?;

        const PREVIOUS_RUN: &str =
            "SELECT cache_key, result_summary FROM public.causal_runs
            WHERE tenant_id=$1 AND target=$2 AND status='success'
              AND ($3::text IS NULL OR cache_key=$3)
            ORDER BY created_at DESC, cache_key LIMIT 1";
        let prepare = format!(
            "PREPARE causal_previous AS {PREVIOUS_RUN};
             PREPARE causal_exact AS {EXACT_RUN};
             PREPARE causal_latest AS {LATEST_RUN};"
        );
        sqlx::raw_sql(sqlx::AssertSqlSafe(prepare))
            .execute(&mut *transaction)
            .await?;

        for (label, execution) in [
            (
                "previous-exact",
                "causal_previous('tenant_a','entity:root','run-b')",
            ),
            ("exact", "causal_exact('tenant_a','run-b','entity:root')"),
            (
                "previous-latest",
                "causal_previous('tenant_a','entity:root',NULL)",
            ),
            ("latest", "causal_latest('tenant_a','entity:root')"),
        ] {
            let explain = format!(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE {execution}"
            );
            let plan: Value = sqlx::query_scalar(sqlx::AssertSqlSafe(explain))
                .fetch_one(&mut *transaction)
                .await?;
            eprintln!("causal replay {label}: {plan}");
        }
        sqlx::raw_sql("DEALLOCATE causal_previous; DEALLOCATE causal_exact; DEALLOCATE causal_latest;")
            .execute(&mut *transaction)
            .await?;
        transaction.rollback().await?;

        Ok(())
    }
}
