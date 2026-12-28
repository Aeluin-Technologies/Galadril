//! PostgreSQL pool with transaction-local tenant isolation.

use std::str::FromStr;
use std::sync::Arc;

use anyhow::{Context, Result, bail};
use sqlx::migrate::Migrator;
use sqlx::pool::PoolConnection;
use sqlx::postgres::{
    PgAdvisoryLock, PgAdvisoryLockGuard, PgAdvisoryLockKey, PgConnectOptions,
    PgListener, PgPoolOptions,
};
use sqlx::{Connection as _, PgPool, Postgres, Transaction};

use crate::application::ports::pengolo_store::{LibraryChange, LibraryScope};
use crate::domain::validate_tenant_id;

static GATEWAY_MIGRATOR: Migrator =
    sqlx::migrate!("../../schemas/postgres/gateway_migrations");

/// A shared pool that can only produce tenant-scoped transactions explicitly.
#[derive(Clone)]
pub struct Database {
    pool: PgPool,
    notifications: Arc<LibraryNotifications>,
}

/// Tenant lifecycle guarded on a single PostgreSQL session.
pub(super) struct TenantLifecycle<'tenant> {
    tenant_id: &'tenant str,
    guard: PgAdvisoryLockGuard<PoolConnection<Postgres>>,
}

impl TenantLifecycle<'_> {
    /// Begin a transaction scoped to the tenant whose lifecycle is locked.
    pub(super) async fn transaction(
        &mut self,
    ) -> Result<Transaction<'_, Postgres>> {
        let mut transaction = self
            .guard
            .begin()
            .await
            .context("Failed to begin lifecycle transaction")?;
        install_tenant_context(&mut transaction, self.tenant_id).await?;
        Ok(transaction)
    }

    /// Release the lifecycle lock after the final projection completes.
    pub(super) async fn release_now(self) -> Result<()> {
        self.guard.release_now().await?;
        Ok(())
    }
}

async fn install_tenant_context(
    transaction: &mut Transaction<'_, Postgres>,
    tenant_id: &str,
) -> Result<()> {
    sqlx::query("SELECT set_config('app.tenant_id', $1, true)")
        .bind(tenant_id)
        .execute(&mut **transaction)
        .await
        .context("Failed to set tenant context")?;
    Ok(())
}

struct LibraryNotifications {
    sender: tokio::sync::broadcast::Sender<LibraryChange>,
    task: tokio::task::AbortHandle,
}

impl Drop for LibraryNotifications {
    fn drop(&mut self) {
        self.task.abort();
    }
}

impl LibraryNotifications {
    async fn connect(url: &str) -> Result<Self> {
        // LISTEN needs a dedicated session; reserving an application
        // connection would deadlock transaction pools configured with
        // a single connection.
        let mut listener = PgListener::connect(url).await?;
        listener.listen("pengolo_library").await?;
        let (sender, _) = tokio::sync::broadcast::channel(256);
        let output = sender.clone();
        let task = tokio::spawn(async move {
            loop {
                let change = match listener.try_recv().await {
                    Ok(Some(message)) => {
                        match serde_json::from_str::<LibraryScope>(
                            message.payload(),
                        ) {
                            Ok(scope) => LibraryChange::Scope(Arc::new(scope)),
                            Err(_) => {
                                tracing::warn!(
                                    event.name =
                                        "pengolo.library.invalid_notification"
                                );
                                continue;
                            },
                        }
                    },
                    Ok(None) => LibraryChange::Resync,
                    Err(_) => {
                        tracing::warn!(
                            event.name =
                                "pengolo.library.listener_unavailable"
                        );
                        tokio::time::sleep(std::time::Duration::from_secs(1))
                            .await;
                        continue;
                    },
                };
                if output.receiver_count() > 0 && output.send(change).is_err()
                {
                    tracing::debug!(
                        event.name = "pengolo.library.subscriber_disconnected"
                    );
                }
            }
        });
        Ok(Self {
            sender,
            task: task.abort_handle(),
        })
    }
}

impl Database {
    /// Exposes only a tenant identifier to the promotion reconciler.
    pub(super) async fn ingestion_tenant(
        &self,
        now: i64,
    ) -> Result<Option<String>> {
        let mut tx = self.pool.begin().await?;
        sqlx::query(
            "SELECT set_config('app.ingestion_maintenance','on',true)",
        )
        .execute(&mut *tx)
        .await?;
        let tenant=sqlx::query_scalar("SELECT tenant_id FROM ingestion_reconciliation WHERE due_ms <= $1 ORDER BY due_ms,tenant_id LIMIT 1").bind(now).fetch_optional(&mut *tx).await?;
        tx.commit().await?;
        Ok(tenant)
    }

    /// Enumerates only tenants with due private archive jobs. The inventory
    /// policy cannot disclose scope, revision contents or publication pins.
    pub(super) async fn archive_tenants(&self) -> Result<Vec<String>> {
        let mut tx = self.pool.begin().await?;
        sqlx::query(
            "SELECT set_config('app.gol_archive_maintenance','on',true)",
        )
        .execute(&mut *tx)
        .await?;
        let tenants = sqlx::query_scalar(
            "SELECT tenant_id FROM gol_instance_archive_schedule
             WHERE due_at <= statement_timestamp()
             GROUP BY tenant_id ORDER BY min(due_at), tenant_id LIMIT 32",
        )
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(tenants)
    }

    /// Lists tenants by their oldest eligible indexing job.
    pub async fn document_index_tenants(&self) -> Result<Vec<String>> {
        let mut tx = self.pool.begin().await?;
        sqlx::query(
            "SELECT set_config('app.retrieval_maintenance','on',true)",
        )
        .execute(&mut *tx)
        .await?;
        let tenants = sqlx::query_scalar(
            r#"
            SELECT tenant_id
            FROM retrieval_jobs
            WHERE attempts < 8
              AND next_attempt <= (extract(epoch FROM statement_timestamp()) * 1000)::bigint
              AND lease_expires <= (extract(epoch FROM statement_timestamp()) * 1000)::bigint
            GROUP BY tenant_id
            ORDER BY min(greatest(next_attempt, lease_expires)), tenant_id
            LIMIT 32
            "#,
        )
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(tenants)
    }

    /// Resolves only the exact opaque credential, before installing its
    /// tenant.
    pub async fn pengolo_capability(
        &self,
        token: &str,
    ) -> Result<(String, String, bool)> {
        let mut tx = self.pool.begin().await?;
        sqlx::query("SELECT set_config('app.pengolo_capability', $1, true)")
            .bind(token)
            .execute(&mut *tx)
            .await?;
        let scope = sqlx::query_as::<_, (String, String, bool)>("SELECT tenant_id, generation_id, temporary FROM pengolo_capabilities WHERE token=$1").bind(token).fetch_optional(&mut *tx).await?.context("Invalid generation capability")?;
        tx.commit().await?;
        Ok(scope)
    }

    /// The maintenance exception exposes deadlines and tenant identifiers
    /// only.
    pub async fn pengolo_cleanup_tenants(&self) -> Result<Vec<String>> {
        let mut tx = self.pool.begin().await?;
        sqlx::query(
            "SELECT set_config('app.pengolo_maintenance', 'on', true)",
        )
        .execute(&mut *tx)
        .await?;
        let tenants = sqlx::query_scalar(
            r#"
            SELECT tenant_id
            FROM pengolo_retention
            WHERE expires_at <= (extract(epoch FROM statement_timestamp()) * 1000)::bigint
            GROUP BY tenant_id
            ORDER BY min(expires_at), tenant_id
            LIMIT 100
            "#,
        )
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(tenants)
    }

    /// Reclaims ciphertext through expired locators only. The maintenance
    /// context cannot read vault values.
    ///
    /// # Errors
    /// Returns storage errors so the maintenance scheduler can retry.
    pub(super) async fn expire_vault_entries(&self) -> Result<()> {
        let mut tx = self.pool.begin().await?;
        sqlx::query("SELECT set_config('app.vault_maintenance', 'on', true)")
            .execute(&mut *tx)
            .await?;
        sqlx::query(
            "WITH expired AS (
               SELECT tenant_id, scope_id, reference FROM plugin_vault_retention
               WHERE expires_at <= extract(epoch FROM statement_timestamp())
               ORDER BY expires_at LIMIT 100
             )
             DELETE FROM plugin_vault_retention USING expired
             WHERE plugin_vault_retention.tenant_id = expired.tenant_id
               AND plugin_vault_retention.scope_id = expired.scope_id
               AND plugin_vault_retention.reference = expired.reference",
        )
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(())
    }

    /// Keeps lifecycle serialization across durable commits and native grants.
    ///
    /// The guard owns its pooled session and queues unlock when dropped.
    pub(super) async fn tenant_lifecycle<'tenant>(
        &self,
        tenant_id: &'tenant str,
    ) -> Result<TenantLifecycle<'tenant>> {
        let tenant_id = validate_tenant_id(tenant_id)?;
        let mut connection = self.pool.acquire().await?;
        let key: i64 =
            sqlx::query_scalar("SELECT hashtextextended($1,713059)")
                .bind(tenant_id)
                .fetch_one(&mut *connection)
                .await?;
        let guard = PgAdvisoryLock::with_key(PgAdvisoryLockKey::BigInt(key))
            .acquire(connection)
            .await
            .context("Failed to acquire tenant lifecycle lock")?;
        Ok(TenantLifecycle { tenant_id, guard })
    }

    /// Serializes a tenant lifecycle mutation entirely inside one transaction.
    pub(super) async fn tenant_lifecycle_transaction(
        &self,
        tenant_id: &str,
    ) -> Result<Transaction<'static, Postgres>> {
        let mut transaction = self.tenant(tenant_id).await?;
        sqlx::query(
            "SELECT pg_advisory_xact_lock(hashtextextended($1,713059))",
        )
        .bind(tenant_id)
        .execute(&mut *transaction)
        .await
        .context("Failed to acquire tenant lifecycle transaction lock")?;
        Ok(transaction)
    }

    /// Connects the application pool.
    pub async fn connect(database_url: &str) -> Result<Self> {
        Self::connect_with_limit(database_url, 10).await
    }

    /// Connects a pool with an explicit limit, primarily for contention tests.
    pub async fn connect_with_limit(
        database_url: &str,
        max_connections: u32,
    ) -> Result<Self> {
        let options = PgConnectOptions::from_str(database_url)
            .context("Failed to parse database URL")?;
        let pool = PgPoolOptions::new()
            .max_connections(max_connections)
            .connect_with(options)
            .await
            .context("Failed to create PostgreSQL connection pool")?;
        GATEWAY_MIGRATOR
            .run(&pool)
            .await
            .context("Failed to apply Gateway PostgreSQL migrations")?;
        let notifications =
            Arc::new(LibraryNotifications::connect(database_url).await?);
        Ok(Self {
            pool,
            notifications,
        })
    }

    pub fn library_changes(
        &self,
    ) -> tokio::sync::broadcast::Receiver<LibraryChange> {
        self.notifications.sender.subscribe()
    }

    /// Begins a transaction and installs tenant context before any query.
    pub async fn tenant(
        &self,
        tenant_id: &str,
    ) -> Result<Transaction<'static, Postgres>> {
        let tenant_id = validate_tenant_id(tenant_id)?;
        let mut transaction = self
            .pool
            .begin()
            .await
            .context("Failed to begin tenant transaction")?;
        install_tenant_context(&mut transaction, tenant_id).await?;
        Ok(transaction)
    }

    /// The private journal starts its own transaction and sets both RLS keys
    /// before touching any journal row. Do not share the session with readers.
    pub(super) async fn journal_session(
        &self,
    ) -> Result<PoolConnection<Postgres>> {
        Ok(self.pool.acquire().await?)
    }

    /// Exposes the unscoped pool only to security integration tests.
    #[cfg(test)]
    pub fn system(&self) -> &PgPool {
        &self.pool
    }

    /// Rejects an application identity or tenant table that can bypass RLS.
    pub async fn verify_security(&self) -> Result<()> {
        let unsafe_role: bool = sqlx::query_scalar(
            r#"
            SELECT role.rolsuper OR role.rolbypassrls
            FROM pg_roles AS role
            WHERE role.rolname = current_user
            "#,
        )
        .fetch_one(&self.pool)
        .await
        .context("Failed to inspect application role")?;
        if unsafe_role {
            bail!("Application role can bypass tenant RLS");
        }

        let insecure_tables: i64 = sqlx::query_scalar(
            r#"
            SELECT COUNT(*)
            FROM pg_class AS table_class
            JOIN pg_namespace AS namespace
              ON namespace.oid = table_class.relnamespace
            JOIN pg_attribute AS tenant_column
              ON tenant_column.attrelid = table_class.oid
             AND tenant_column.attname = 'tenant_id'
             AND NOT tenant_column.attisdropped
            WHERE namespace.nspname = 'public'
              AND table_class.relkind IN ('r', 'p')
              AND (NOT table_class.relrowsecurity OR NOT table_class.relforcerowsecurity)
            "#,
        )
        .fetch_one(&self.pool)
        .await
        .context("Failed to inspect tenant tables")?;
        if insecure_tables != 0 {
            bail!("Tenant tables must force RLS");
        }
        Ok(())
    }
}

/// Returns the tenant schema used by Apache AGE.
pub fn tenant_schema_name(tenant_id: &str) -> Result<String> {
    Ok(format!("tenant_{}", validate_tenant_id(tenant_id)?))
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use anyhow::{Context, Result};
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ImageExt;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;
    use tokio::sync::Barrier;

    use super::{Database, GATEWAY_MIGRATOR, tenant_schema_name};

    const ROLE_SQL: &str = r#"
        CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS
            PASSWORD 'galadril_app';
        GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;
        CREATE TABLE platform_health (value INTEGER NOT NULL);
        INSERT INTO platform_health (value) VALUES (42);
        GRANT SELECT ON platform_health TO galadril_app;
    "#;
    const GATEWAY_SQL: &str = concat!(
        include_str!(
            "../../../../../../schemas/postgres/gateway_migrations/202608270001_iam.sql"
        ),
        include_str!(
            "../../../../../../schemas/postgres/gateway_migrations/202608270002_audit.sql"
        ),
        include_str!(
            "../../../../../../schemas/postgres/gateway_migrations/202608270003_conversations.sql"
        ),
        include_str!(
            "../../../../../../schemas/postgres/gateway_migrations/202608270005_security.sql"
        ),
    );

    #[test]
    fn sqlx_owns_the_ordered_gateway_migration_history() {
        let versions = GATEWAY_MIGRATOR
            .iter()
            .map(|migration| migration.version)
            .collect::<Vec<_>>();

        assert!(versions.contains(&202610040001));
        assert!(versions.contains(&202610040002));
        assert!(versions.contains(&202610040003));
        assert!(versions.windows(2).all(|pair| {
            pair.first()
                .zip(pair.get(1))
                .is_some_and(|(left, right)| left < right)
        }));
    }

    #[tokio::test]
    async fn maintenance_prefers_earliest_eligible_tenant_and_breaks_ties()
    -> Result<()> {
        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?,
        ))
        .await?;
        for (tenant, deadline) in
            [("tenant_a", 2_i64), ("tenant_c", 1), ("tenant_b", 1)]
        {
            let mut tx = database.tenant(tenant).await?;
            sqlx::query("INSERT INTO pengolo_records(tenant_id,kind,id,owner_id,revision,updated_at,data) VALUES ($1,'file',repeat('a',32),'owner',1,0,'{}')")
                .bind(tenant).execute(&mut *tx).await?;
            sqlx::query("INSERT INTO retrieval_jobs(tenant_id,source_id,source_checksum,next_attempt) VALUES ($1,repeat('a',32),'checksum',$2)")
                .bind(tenant).bind(deadline).execute(&mut *tx).await?;
            sqlx::query("INSERT INTO pengolo_retention(tenant_id,kind,id,temporary,expires_at) VALUES ($1,'file',repeat('a',32),false,$2)")
                .bind(tenant).bind(deadline).execute(&mut *tx).await?;
            tx.commit().await?;
        }
        for (tenant, deadline, lease_expiry, attempts) in [
            ("tenant_deferred", i64::MAX, 0_i64, 0_i32),
            ("tenant_leased", 0, i64::MAX, 1),
            ("tenant_exhausted", 0, 0, 8),
        ] {
            let mut tx = database.tenant(tenant).await?;
            sqlx::query(
                "INSERT INTO pengolo_records
                 (tenant_id, kind, id, owner_id, revision, updated_at, data)
                 VALUES ($1, 'file', repeat('b', 32), 'owner', 1, 0, '{}')",
            )
            .bind(tenant)
            .execute(&mut *tx)
            .await?;
            sqlx::query(
                "INSERT INTO retrieval_jobs
                 (tenant_id, source_id, source_checksum, next_attempt, lease_expires, attempts, lease)
                 VALUES ($1, repeat('b', 32), 'checksum', $2, $3, $4, $5)",
            )
            .bind(tenant)
            .bind(deadline)
            .bind(lease_expiry)
            .bind(attempts)
            .bind((lease_expiry != 0).then_some("active"))
            .execute(&mut *tx)
            .await?;
            tx.commit().await?;
        }

        let expected = ["tenant_b", "tenant_c", "tenant_a"];
        assert_eq!(database.document_index_tenants().await?, expected);
        assert_eq!(database.pengolo_cleanup_tenants().await?, expected);
        Ok(())
    }

    #[test]
    fn derives_stable_age_schema() {
        assert!(matches!(
            tenant_schema_name("acme"),
            Ok(ref schema) if schema == "tenant_acme"
        ));
    }

    #[tokio::test]
    async fn library_notifications_follow_commits_without_reserving_the_pool()
    -> Result<()> {
        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
            ),
            1,
        )
        .await?;
        let mut changes = database.library_changes();
        let mut tx = database.tenant("acme").await?;
        sqlx::query("INSERT INTO pengolo_records (tenant_id,kind,id,owner_id,updated_at,data) VALUES ('acme','file','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','owner',1,'{}')")
            .execute(&mut *tx).await?;
        assert!(
            tokio::time::timeout(
                std::time::Duration::from_millis(100),
                changes.recv()
            )
            .await
            .is_err()
        );
        tx.commit().await?;
        let change = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            changes.recv(),
        )
        .await??;
        assert!(change.matches("acme", "owner", None));
        assert!(!change.matches("other", "owner", None));
        assert!(!change.matches("acme", "someone", None));
        let mut tx = database.tenant("acme").await?;
        sqlx::query("UPDATE pengolo_records SET project_id='project' WHERE tenant_id='acme' AND kind='file'")
            .execute(&mut *tx).await?;
        tx.commit().await?;
        let change = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            changes.recv(),
        )
        .await??;
        assert!(change.matches("acme", "owner", None));
        let change = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            changes.recv(),
        )
        .await??;
        assert!(change.matches("acme", "member", Some("project")));
        assert!(!change.matches("acme", "owner", None));
        let mut tx = database.tenant("acme").await?;
        sqlx::query("DELETE FROM pengolo_records WHERE tenant_id='acme' AND kind='file'")
            .execute(&mut *tx).await?;
        tx.rollback().await?;
        assert!(
            tokio::time::timeout(
                std::time::Duration::from_millis(100),
                changes.recv()
            )
            .await
            .is_err()
        );
        Ok(())
    }

    #[test]
    fn gateway_schema_defines_immutable_tenant_audit_history() {
        let normalized = GATEWAY_SQL.to_ascii_lowercase();
        assert!(
            normalized.contains("create table if not exists audit_events")
        );
        assert!(normalized.contains("force row level security"));
        assert!(normalized.contains("audit_events_immutable"));
        assert!(
            normalized.contains(
                "'grant select, insert on public.%i to galadril_app'"
            )
        );
        assert!(
            !normalized.contains(
                "grant select, insert, update, delete on audit_events"
            )
        );
    }

    #[test]
    fn gateway_schema_defines_tenant_isolated_conversation_history() {
        let normalized = GATEWAY_SQL.to_ascii_lowercase();
        for table in [
            "conversations",
            "conversation_messages",
            "conversation_message_revisions",
            "conversation_message_attachments",
        ] {
            assert!(
                normalized
                    .contains(&format!("create table if not exists {table}"))
            );
        }
        assert!(
            normalized.contains("conversation_message_revisions_immutable")
        );
        assert!(normalized.contains("active_generation_id"));
        assert!(normalized.contains("deleted_at"));
        assert!(normalized.contains("conversations_active_generation_fk"));
        assert!(normalized.contains("message_revisions_current_message_fk"));
    }

    #[test]
    fn gateway_schema_contains_no_registry_artifact_persistence() {
        let normalized = GATEWAY_SQL.to_ascii_lowercase();

        assert!(!normalized.contains("pipeline_definitions"));
        assert!(!normalized.contains("pipeline_revisions"));
        assert!(!normalized.contains("ontology_definitions"));
        assert!(!normalized.contains("ontology_revisions"));
    }

    #[tokio::test]
    async fn pool_context_is_transaction_local_under_contention() -> Result<()>
    {
        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await
            .context("Failed to start PostgreSQL testcontainer")?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database_url = format!(
            "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
        );
        let database = Database::connect_with_limit(&database_url, 3).await?;
        database.verify_security().await?;
        let registry_artifact_tables: i64 = sqlx::query_scalar(
            r#"
            SELECT COUNT(*)
            FROM pg_class AS table_class
            JOIN pg_namespace AS namespace
              ON namespace.oid = table_class.relnamespace
            WHERE namespace.nspname = 'public'
              AND table_class.relkind IN ('r', 'p')
              AND table_class.relname IN (
                'pipeline_definitions', 'pipeline_revisions',
                'ontology_definitions', 'ontology_revisions'
              )
            "#,
        )
        .fetch_one(database.system())
        .await?;
        anyhow::ensure!(registry_artifact_tables == 0);

        for (tenant_id, user_id) in
            [("tenant_a", "user_a"), ("tenant_b", "user_b")]
        {
            let mut transaction = database.tenant(tenant_id).await?;
            sqlx::query(
                "INSERT INTO iam_users (tenant_id, user_id) VALUES ($1, $2)",
            )
            .bind(tenant_id)
            .bind(user_id)
            .execute(&mut *transaction)
            .await?;
            transaction.commit().await?;
        }

        let barrier = Arc::new(Barrier::new(3));
        let mut tasks = Vec::with_capacity(3);
        for (tenant_id, own_user, other_user) in [
            ("tenant_a", "user_a", "user_b"),
            ("tenant_b", "user_b", "user_a"),
        ] {
            let database = database.clone();
            let barrier = Arc::clone(&barrier);
            tasks.push(tokio::spawn(async move {
                let mut transaction = database.tenant(tenant_id).await?;
                barrier.wait().await;
                let current: String = sqlx::query_scalar(
                    "SELECT current_setting('app.tenant_id', true)",
                )
                .fetch_one(&mut *transaction)
                .await?;
                let own: i64 = sqlx::query_scalar(
                    "SELECT COUNT(*) FROM iam_users WHERE user_id = $1",
                )
                .bind(own_user)
                .fetch_one(&mut *transaction)
                .await?;
                let other: i64 = sqlx::query_scalar(
                    "SELECT COUNT(*) FROM iam_users WHERE user_id = $1",
                )
                .bind(other_user)
                .fetch_one(&mut *transaction)
                .await?;
                transaction.commit().await?;
                anyhow::ensure!(current == tenant_id);
                anyhow::ensure!(own == 1);
                anyhow::ensure!(other == 0);
                Result::<()>::Ok(())
            }));
        }

        let system_database = database.clone();
        let system_barrier = Arc::clone(&barrier);
        tasks.push(tokio::spawn(async move {
            system_barrier.wait().await;
            let tenant_rows: i64 =
                sqlx::query_scalar("SELECT COUNT(*) FROM iam_users")
                    .fetch_one(system_database.system())
                    .await?;
            let health: i32 =
                sqlx::query_scalar("SELECT value FROM platform_health")
                    .fetch_one(system_database.system())
                    .await?;
            anyhow::ensure!(tenant_rows == 0);
            anyhow::ensure!(health == 42);
            Result::<()>::Ok(())
        }));

        for task in tasks {
            task.await.context("Database isolation task failed")??;
        }

        // More operations than connections force deterministic connection
        // reuse.
        for index in 0..32 {
            let tenant_id = if index % 2 == 0 {
                "tenant_a"
            } else {
                "tenant_b"
            };
            let expected_user =
                if index % 2 == 0 { "user_a" } else { "user_b" };
            let mut transaction = database.tenant(tenant_id).await?;
            let users: Vec<String> =
                sqlx::query_scalar("SELECT user_id FROM iam_users")
                    .fetch_all(&mut *transaction)
                    .await?;
            transaction.commit().await?;
            anyhow::ensure!(users == [expected_user]);
        }
        Ok(())
    }

    #[tokio::test]
    async fn concurrent_administrator_suspensions_preserve_an_active_caller()
    -> Result<()> {
        use crate::adapters::outbound::database::iam::PgIamStore;
        use crate::application::ports::iam_store::{
            IamStore, UserMutationDenied,
        };

        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
            ),
            4,
        )
        .await?;
        let iam = PgIamStore::new(database);
        for upsert in [false, true] {
            iam.create_user("tenant_a", "admin_a", true).await?;
            iam.create_user("tenant_a", "admin_b", true).await?;
            let (first, second) = tokio::join!(
                iam.set_user_guarded(
                    "tenant_a", "admin_a", "admin_b", false, upsert
                ),
                iam.set_user_guarded(
                    "tenant_a", "admin_b", "admin_a", false, upsert
                )
            );
            anyhow::ensure!(first.is_ok() != second.is_ok());
            let users = iam.list_users("tenant_a", 10).await?;
            anyhow::ensure!(
                users.iter().filter(|user| user.is_active).count() == 1
            );
            anyhow::ensure!(
                iam.set_user_guarded(
                    "tenant_a", "admin_a", "admin_a", false, upsert
                )
                .await
                .err()
                .and_then(|error| error.downcast::<UserMutationDenied>().ok()) ==
                    Some(UserMutationDenied::OwnAccount)
            );
            anyhow::ensure!(
                iam.set_user_guarded(
                    "tenant_b", "admin_a", "outsider", false, upsert
                )
                .await
                .err()
                .and_then(|error| error.downcast::<UserMutationDenied>().ok()) ==
                    Some(UserMutationDenied::InactiveAdministrator)
            );
        }
        Ok(())
    }

    #[tokio::test]
    async fn rls_rejects_cross_tenant_writes_without_leaking_context()
    -> Result<()> {
        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await
            .context("Failed to start PostgreSQL testcontainer")?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
            ),
            1,
        )
        .await?;

        for (tenant_id, user_id) in
            [("tenant_a", "user_a"), ("tenant_b", "user_b")]
        {
            let mut transaction = database.tenant(tenant_id).await?;
            sqlx::query(
                "INSERT INTO iam_users (tenant_id, user_id) VALUES ($1, $2)",
            )
            .bind(tenant_id)
            .bind(user_id)
            .execute(&mut *transaction)
            .await?;
            transaction.commit().await?;
        }

        let mut transaction = database.tenant("tenant_a").await?;
        let updated = sqlx::query(
            "UPDATE iam_users SET is_active = FALSE WHERE user_id = 'user_b'",
        )
        .execute(&mut *transaction)
        .await?;
        let deleted =
            sqlx::query("DELETE FROM iam_users WHERE user_id = 'user_b'")
                .execute(&mut *transaction)
                .await?;
        anyhow::ensure!(updated.rows_affected() == 0);
        anyhow::ensure!(deleted.rows_affected() == 0);
        transaction.commit().await?;

        let mut transaction = database.tenant("tenant_a").await?;
        let forged = sqlx::query(
            "INSERT INTO iam_users (tenant_id, user_id) VALUES ('tenant_b', 'forged')",
        )
        .execute(&mut *transaction)
        .await;
        anyhow::ensure!(forged.is_err());
        transaction.rollback().await?;

        let mut transaction = database.tenant("tenant_a").await?;
        let moved = sqlx::query(
            "UPDATE iam_users SET tenant_id = 'tenant_b' WHERE user_id = 'user_a'",
        )
        .execute(&mut *transaction)
        .await;
        anyhow::ensure!(moved.is_err());
        transaction.rollback().await?;

        for (tenant_id, expected_user) in
            [("tenant_a", "user_a"), ("tenant_b", "user_b")]
        {
            let mut transaction = database.tenant(tenant_id).await?;
            let users: Vec<String> =
                sqlx::query_scalar("SELECT user_id FROM iam_users")
                    .fetch_all(&mut *transaction)
                    .await?;
            transaction.commit().await?;
            anyhow::ensure!(users == [expected_user]);
        }

        let visible: i64 =
            sqlx::query_scalar("SELECT COUNT(*) FROM iam_users")
                .fetch_one(database.system())
                .await?;
        anyhow::ensure!(visible == 0);
        Ok(())
    }

    #[tokio::test]
    async fn audit_history_is_immutable_and_tenant_isolated() -> Result<()> {
        use crate::adapters::outbound::database::audit::PgAuditStore;
        use crate::application::ports::audit_store::{
            AuditFilter, AuditOutcome, AuditStore, NewAuditEvent,
        };

        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await
            .context("Failed to start PostgreSQL testcontainer")?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
            ),
            1,
        )
        .await?;

        let audit = PgAuditStore::new(database.clone());
        for (tenant_id, audit_id, actor_id) in [
            ("tenant_a", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "user_a"),
            ("tenant_b", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "user_b"),
        ] {
            audit
                .append(&NewAuditEvent {
                    tenant_id: tenant_id.into(),
                    audit_id: audit_id.into(),
                    operation_id: audit_id.into(),
                    actor_type: "user".into(),
                    actor_id: actor_id.into(),
                    action: "create_user".into(),
                    resource_type: "user".into(),
                    resource_id: actor_id.into(),
                    outcome: AuditOutcome::Succeeded,
                    failure_kind: None,
                    request_id: audit_id.into(),
                    trace_id: None,
                    revision_id: None,
                    publication_id: None,
                    details: serde_json::json!({"source": "fixture"}),
                })
                .await?;
        }

        let mut filter = AuditFilter {
            action: Some("create_user".into()),
            resource_type: Some("user".into()),
            resource_id: Some("user_a".into()),
            outcome: Some(AuditOutcome::Succeeded),
        };
        let events = audit.list("tenant_a", &filter, 1).await?;
        assert!(matches!(events.as_slice(), [event]
            if event.actor_id == "user_a"
                && event.outcome == AuditOutcome::Succeeded
                && event.details == serde_json::json!({"source": "fixture"})
                && event.occurred_at_ms > 0));
        filter.resource_id = Some("user_b".into());
        assert!(audit.list("tenant_a", &filter, 1).await?.is_empty());

        let mut transaction = database.tenant("tenant_a").await?;
        let actors: Vec<String> =
            sqlx::query_scalar("SELECT actor_id FROM audit_events")
                .fetch_all(&mut *transaction)
                .await?;
        anyhow::ensure!(actors == ["user_a"]);
        transaction.commit().await?;

        let mut tie = database.tenant("tenant_a").await?;
        sqlx::query(
            "INSERT INTO audit_events
             (tenant_id, audit_id, operation_id, actor_type, actor_id, action,
              resource_type, resource_id, outcome, request_id, occurred_at)
             SELECT 'tenant_a', id, id, 'user', 'user_a', 'tied_action',
                    'user', 'user_a', 'succeeded', id, to_timestamp(1)
             FROM (VALUES (repeat('c',32)), (repeat('d',32))) AS fixture(id)",
        )
        .execute(&mut *tie)
        .await?;
        tie.commit().await?;

        let tied_filter = AuditFilter {
            action: Some("tied_action".into()),
            ..Default::default()
        };
        let later_id = "d".repeat(32);
        let earlier_id = "c".repeat(32);
        let first = audit.list("tenant_a", &tied_filter, 1).await?;
        assert!(
            first
                .iter()
                .map(|event| event.audit_id.as_str())
                .eq([later_id.as_str()])
        );
        let pair = audit.list("tenant_a", &tied_filter, 2).await?;
        assert!(
            pair.iter()
                .map(|event| event.audit_id.as_str())
                .eq([later_id.as_str(), earlier_id.as_str()])
        );

        let mut transaction = database.tenant("tenant_a").await?;
        let forged = sqlx::query(
            r#"
            INSERT INTO audit_events (
                tenant_id, audit_id, operation_id, actor_type, actor_id,
                action, resource_type, resource_id, outcome, request_id
            ) VALUES ('tenant_b', 'cccccccccccccccccccccccccccccccc',
                      'cccccccccccccccccccccccccccccccc', 'user', 'user_a',
                      'create_user', 'user', 'forged', 'succeeded', 'request')
            "#,
        )
        .execute(&mut *transaction)
        .await;
        anyhow::ensure!(forged.is_err());
        transaction.rollback().await?;

        for statement in [
            "UPDATE audit_events SET outcome = 'failed'",
            "DELETE FROM audit_events",
        ] {
            let mut transaction = database.tenant("tenant_a").await?;
            let mutation =
                sqlx::query(statement).execute(&mut *transaction).await;
            anyhow::ensure!(mutation.is_err());
            transaction.rollback().await?;
        }

        let visible: i64 =
            sqlx::query_scalar("SELECT COUNT(*) FROM audit_events")
                .fetch_one(database.system())
                .await?;
        anyhow::ensure!(visible == 0);
        Ok(())
    }

    #[tokio::test]
    async fn conversation_history_remains_tenant_isolated() -> Result<()> {
        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await
            .context("Failed to start PostgreSQL testcontainer")?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
            ),
            1,
        )
        .await?;

        for (tenant_id, marker) in [("tenant_a", 'a'), ("tenant_b", 'b')] {
            let conversation_id = marker.to_string().repeat(32);
            let message_id =
                marker.to_ascii_uppercase().to_string().repeat(32);
            let mut transaction = database.tenant(tenant_id).await?;
            sqlx::query(
                r#"
                INSERT INTO conversations (
                    tenant_id, conversation_id, owner_id, title
                ) VALUES ($1, $2, $3, 'Tenant conversation')
                "#,
            )
            .bind(tenant_id)
            .bind(&conversation_id)
            .bind(format!("user_{marker}"))
            .execute(&mut *transaction)
            .await?;
            sqlx::query(
                r#"
                INSERT INTO conversation_messages (
                    tenant_id, conversation_id, message_id, role, content,
                    created_by
                ) VALUES ($1, $2, $3, 'user', 'hello', $4)
                "#,
            )
            .bind(tenant_id)
            .bind(&conversation_id)
            .bind(&message_id)
            .bind(format!("user_{marker}"))
            .execute(&mut *transaction)
            .await?;
            sqlx::query(
                r#"
                INSERT INTO conversation_message_revisions (
                    tenant_id, conversation_id, message_id, revision,
                    content, status, changed_by
                ) VALUES ($1, $2, $3, 1, 'hello', 'completed', $4)
                "#,
            )
            .bind(tenant_id)
            .bind(&conversation_id)
            .bind(&message_id)
            .bind(format!("user_{marker}"))
            .execute(&mut *transaction)
            .await?;
            transaction.commit().await?;
        }

        let mut transaction = database.tenant("tenant_a").await?;
        let conversation_count: i64 =
            sqlx::query_scalar("SELECT COUNT(*) FROM conversations")
                .fetch_one(&mut *transaction)
                .await?;
        let message_count: i64 = sqlx::query_scalar(
            "SELECT COUNT(*) FROM conversation_message_revisions",
        )
        .fetch_one(&mut *transaction)
        .await?;
        anyhow::ensure!(conversation_count == 1);
        anyhow::ensure!(message_count == 1);
        transaction.commit().await?;

        for statement in
            ["UPDATE conversation_message_revisions SET content = 'changed'"]
        {
            let mut transaction = database.tenant("tenant_a").await?;
            let mutation =
                sqlx::query(statement).execute(&mut *transaction).await;
            anyhow::ensure!(mutation.is_err());
            transaction.rollback().await?;
        }

        let visible_conversations: i64 =
            sqlx::query_scalar("SELECT COUNT(*) FROM conversations")
                .fetch_one(database.system())
                .await?;
        anyhow::ensure!(visible_conversations == 0);
        Ok(())
    }
}
