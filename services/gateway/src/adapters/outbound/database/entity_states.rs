//! PostgreSQL adapter for searching and fetching entity states.

use anyhow::{Context, Result, bail};
use sqlx::Row;
use sqlx::postgres::PgRow;
use sqlx::types::time::OffsetDateTime;

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::entity_state_store::{
    EntityStateRow, EntityStateStore,
};

const HARD_LIMIT: i64 = 50;

pub struct PgEntityStateStore {
    database: Database,
}

impl PgEntityStateStore {
    /// Creates the PostgreSQL entity-state adapter.
    pub fn new(database: Database) -> Self {
        Self { database }
    }

    /// Bounds SQL result counts to the stable public search contract.
    fn clamp_limit(limit: usize) -> i64 {
        i64::try_from(limit)
            .unwrap_or(i64::MAX)
            .clamp(1, HARD_LIMIT)
    }

    /// Trims and validates free-text state searches.
    fn normalize_query(q: &str) -> Result<&str> {
        let s = q.trim();
        if s.is_empty() {
            bail!("Search query is empty");
        }
        Ok(s)
    }

    /// Preserves SQL NULL and releases the wire buffer after decoding the row.
    fn decode_state(row: &PgRow) -> Result<EntityStateRow> {
        let event_time: Option<OffsetDateTime> = row.try_get("event_time")?;

        Ok(EntityStateRow {
            entity_id: row.try_get("entity_id")?,
            metadata: row.try_get("state_value")?,
            state_type: row.try_get("state_type")?,
            created_at_ms: event_time.map(|time| {
                time.unix_timestamp() * 1000 +
                    i64::from(time.nanosecond()) / 1_000_000
            }),
        })
    }
}

#[async_trait::async_trait]
impl EntityStateStore for PgEntityStateStore {
    /// Searches name-bearing tenant state rows through RLS.
    async fn search_by_name(
        &self,
        tenant_id: &str,
        query: &str,
        limit: usize,
    ) -> Result<Vec<EntityStateRow>> {
        self.search_by_name_page(tenant_id, query, limit, 0).await
    }

    async fn search_by_name_page(
        &self,
        tenant_id: &str,
        query: &str,
        limit: usize,
        offset: u32,
    ) -> Result<Vec<EntityStateRow>> {
        let q = Self::normalize_query(query)?;
        let lim = Self::clamp_limit(limit);

        let mut tx = self.database.tenant(tenant_id).await?;
        let rows = sqlx::query(
            r#"
            SELECT entity_id, state_value, state_type, event_time
            FROM entity_states
            WHERE tenant_id = $1
              AND search_text_matches(COALESCE(state_value->>'name', '') || ' ' || COALESCE(state_value->>'label', '') || ' ' || entity_id, $2)
            ORDER BY event_time DESC, entity_id, state_type, event_id
            LIMIT $3 OFFSET $4
            "#,
        )
        .bind(tenant_id)
        .bind(q)
        .bind(lim)
        .bind(i64::from(offset))
        .fetch_all(&mut *tx)
        .await
        .context("Failed to search entity_states by state_value.name")?;

        tx.commit()
            .await
            .context("Failed to commit tenant search transaction")?;

        rows.into_iter()
            .map(|row| Self::decode_state(&row))
            .collect()
    }

    /// Loads recent state rows for one tenant-local entity.
    async fn latest_states_for_entity(
        &self,
        tenant_id: &str,
        entity_id: &str,
        limit: usize,
    ) -> Result<Vec<EntityStateRow>> {
        self.latest_states_page(tenant_id, entity_id, limit, 0)
            .await
    }

    async fn latest_states_page(
        &self,
        tenant_id: &str,
        entity_id: &str,
        limit: usize,
        offset: u32,
    ) -> Result<Vec<EntityStateRow>> {
        let lim = Self::clamp_limit(limit);

        let mut tx = self.database.tenant(tenant_id).await?;

        let rows = sqlx::query(
            r#"
            SELECT entity_id, state_value, state_type, event_time
            FROM entity_states
            WHERE tenant_id = $1
              AND entity_id = $2
            ORDER BY event_time DESC, entity_id, state_type, event_id
            LIMIT $3 OFFSET $4
            "#,
        )
        .bind(tenant_id)
        .bind(entity_id)
        .bind(lim)
        .bind(i64::from(offset))
        .fetch_all(&mut *tx)
        .await
        .context("Failed to fetch latest entity_states")?;

        tx.commit()
            .await
            .context("Failed to commit tenant latest_states transaction")?;

        rows.into_iter()
            .map(|row| Self::decode_state(&row))
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ImageExt as _;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;

    use super::*;

    #[tokio::test]
    async fn states_at_the_same_time_page_by_event_id() -> Result<()> {
        use std::time::Duration;

        let server = Postgres::default()
            .with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{}:{}/postgres",
                server.get_host().await?,
                server.get_host_port_ipv4(5432).await?,
            ),
            2,
        )
        .await?;
        database.verify_security().await?;
        let mut transaction = database.tenant("tenant_a").await?;
        sqlx::raw_sql(r#"
            CREATE TABLE entity_states (
                tenant_id text NOT NULL, entity_id text NOT NULL, event_id text NOT NULL,
                state_type text NOT NULL, event_time timestamptz NOT NULL, state_value jsonb NOT NULL,
                PRIMARY KEY (tenant_id, entity_id, event_id, event_time)
            );
            INSERT INTO entity_states VALUES
                ('tenant_a','entity','event-b','state',to_timestamp(1),'{"name":"alpha","marker":"second"}'),
                ('tenant_a','entity','event-a','state',to_timestamp(1),'{"name":"alpha","marker":"first"}'),
                ('tenant_a','entity','event-c','state',to_timestamp(-0.0005),'{"name":"alpha","marker":"older"}'),
                ('tenant_b','entity','event-0','state',to_timestamp(1),'{"name":"alpha","marker":"hidden"}');
            ALTER TABLE entity_states ENABLE ROW LEVEL SECURITY;
            ALTER TABLE entity_states FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON entity_states
                USING (tenant_id = current_setting('app.tenant_id', true));
        "#).execute(&mut *transaction).await?;
        transaction.commit().await?;

        let store = PgEntityStateStore::new(database.clone());
        for (offset, marker, timestamp) in
            [(0, "first", 1_000), (1, "second", 1_000), (2, "older", -1)]
        {
            let by_name = store
                .search_by_name_page("tenant_a", "alpha", 1, offset)
                .await?;
            let by_entity = store
                .latest_states_page("tenant_a", "entity", 1, offset)
                .await?;
            assert_eq!(by_name, by_entity);
            assert!(matches!(by_name.as_slice(), [row]
                if row.metadata.get("marker").and_then(serde_json::Value::as_str) == Some(marker)
                    && row.created_at_ms == Some(timestamp)));
        }
        assert_eq!(
            store.search_by_name("tenant_a", "alpha", 1).await?,
            store
                .latest_states_for_entity("tenant_a", "entity", 1)
                .await?,
        );
        assert!(
            store
                .latest_states_page("tenant_a", "entity", 1, 3)
                .await?
                .is_empty()
        );

        let mut locked = database.tenant("tenant_a").await?;
        sqlx::query("LOCK TABLE entity_states IN ACCESS EXCLUSIVE MODE")
            .execute(&mut *locked)
            .await?;
        tokio::time::timeout(Duration::from_secs(5), async {
            tokio::select! {
                read = store.latest_states_for_entity("tenant_b", "entity", 1) => {
                    bail!("Tenant read did not wait for the fixture lock: {read:?}")
                }
                blocked = async {
                    loop {
                        sqlx::query("SELECT pg_stat_clear_snapshot()").execute(&mut *locked).await?;
                        let waiting: bool = sqlx::query_scalar(
                            "SELECT EXISTS(SELECT FROM pg_stat_activity
                             WHERE usename=current_user AND wait_event_type='Lock'
                               AND query LIKE '%SELECT entity_id, state_value, state_type, event_time%')",
                        )
                        .fetch_one(&mut *locked).await?;
                        if waiting {
                            return Result::<()>::Ok(());
                        }
                        tokio::time::sleep(Duration::from_millis(10)).await;
                    }
                } => blocked,
            }
        })
        .await
        .context("Failed to observe the blocked tenant state query")??;
        // The read future was dropped while PostgreSQL was waiting for the
        // table lock. Drain its connection before checking both pool slots.
        locked.rollback().await?;
        let mut first = database.system().acquire().await?;
        let mut second = database.system().acquire().await?;
        for connection in [&mut first, &mut second] {
            let state: (Option<String>, i64) = sqlx::query_as(
                "SELECT NULLIF(current_setting('app.tenant_id',true), ''),
                        (SELECT count(*) FROM entity_states)",
            )
            .fetch_one(&mut **connection)
            .await?;
            assert_eq!(state, (None, 0));
        }
        drop((first, second));
        let visible = store
            .latest_states_for_entity("tenant_b", "entity", 1)
            .await?;
        assert!(matches!(visible.as_slice(), [row]
            if row.metadata.get("marker").and_then(serde_json::Value::as_str) == Some("hidden")));
        Ok(())
    }

    #[tokio::test]
    async fn nullable_state_fields_distinguish_null_from_decode_failure()
    -> Result<()> {
        let server =
            Postgres::default().with_tag("18.6-alpine").start().await?;
        let pool = sqlx::PgPool::connect(&format!(
            "postgres://postgres:postgres@{}:{}/postgres",
            server.get_host().await?,
            server.get_host_port_ipv4(5432).await?,
        ))
        .await?;

        let nullable = sqlx::query(
            "SELECT 'state-1'::text AS entity_id, '{}'::jsonb AS state_value, NULL::text AS state_type, NULL::timestamptz AS event_time",
        )
        .fetch_one(&pool)
        .await?;
        let state = PgEntityStateStore::decode_state(&nullable)?;
        assert_eq!(state.state_type, None);
        assert_eq!(state.created_at_ms, None);

        let incompatible = sqlx::query(
            "SELECT 'state-1'::text AS entity_id, '{}'::jsonb AS state_value, 2::int AS state_type, NULL::timestamptz AS event_time",
        )
        .fetch_one(&pool)
        .await?;
        assert!(PgEntityStateStore::decode_state(&incompatible).is_err());
        Ok(())
    }

    #[test]
    fn clamp_limit_enforces_hard_bound() {
        assert_eq!(PgEntityStateStore::clamp_limit(0), 1);
        assert_eq!(PgEntityStateStore::clamp_limit(1), 1);
        assert_eq!(PgEntityStateStore::clamp_limit(999), 50);
    }

    #[test]
    fn normalize_query_rejects_empty() -> anyhow::Result<()> {
        assert!(PgEntityStateStore::normalize_query("").is_err());
        assert!(PgEntityStateStore::normalize_query("  ").is_err());
        assert_eq!(PgEntityStateStore::normalize_query(" x ")?, "x");
        Ok(())
    }
}
