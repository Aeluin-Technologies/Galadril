//! Exercise the real event checks, SQL policy reads and credential revocation.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use anyhow::{Context, Result, bail, ensure};
use loth::engine::{EngineSettings, LothEngine};
use loth::{LothConfig, SchemaMode, TextSource};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::core::{
    IntoContainerPort, WaitFor,
};
use testcontainers_modules::testcontainers::runners::AsyncRunner;
use testcontainers_modules::testcontainers::{GenericImage, ImageExt};

use super::PgSearchStore;
use crate::adapters::outbound::database::connection::Database;
use crate::adapters::outbound::database::entity_states::PgEntityStateStore;
use crate::adapters::outbound::database::iam::PgIamStore;
use crate::adapters::outbound::database::upload_journal::PgUploads;
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingProfiles, EmbeddingUse,
};
use crate::application::usecases::authorization::{
    AuthService, Authorization, GaladrilAuthContext, Permission, QueryContext,
};
use crate::application::usecases::evidence::EvidenceRequest;
use crate::application::usecases::search::SearchService;
use crate::domain::evidence::EvidenceFilter;

struct Chronology;

#[async_trait::async_trait]
impl EmbeddingProfiles for Chronology {
    async fn profiles(
        &self,
        _: &str,
        _: EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>> {
        bail!("chronology must not resolve an embedding profile")
    }
}

// Schedule the real deletion immediately after the authorized lookahead,
// while the first result and its continuation are both still private.
struct RevokingReader {
    authority: AuthService,
    withdraw: AtomicBool,
}

#[async_trait::async_trait]
impl Authorization for RevokingReader {
    async fn upsert_relationship(
        &self,
        kind: &str,
        id: &str,
        relation: &str,
        target: &str,
        subject: &str,
    ) -> Result<()> {
        self.authority
            .upsert_relationship(kind, id, relation, target, subject)
            .await
    }

    async fn delete_relationship(
        &self,
        kind: &str,
        id: &str,
        relation: &str,
        target: &str,
        subject: &str,
    ) -> Result<()> {
        self.authority
            .delete_relationship(kind, id, relation, target, subject)
            .await
    }

    async fn invalidate_tenant_cache(&self, tenant: &str) {
        self.authority.invalidate_tenant_cache(tenant).await;
    }

    async fn is_authorized(
        &self,
        user: &str,
        tenant: &str,
        permission: Permission,
        kind: &str,
        id: &str,
        context: Option<&QueryContext>,
    ) -> Result<bool> {
        let granted = self
            .authority
            .is_authorized(user, tenant, permission, kind, id, context)
            .await?;
        if granted &&
            kind == "event" &&
            id == "last" &&
            self.withdraw.swap(false, Ordering::AcqRel)
        {
            self.delete_relationship(
                "event",
                &format!("{tenant}/first"),
                "reader",
                "user",
                user,
            )
            .await?;
        }
        Ok(granted)
    }
}

fn request(after: Option<&str>) -> EvidenceRequest<'_> {
    EvidenceRequest {
        filter: EvidenceFilter {
            from_ms: 0,
            until_ms: 5000,
            originator: None,
            participant: None,
            correlation_id: None,
            document_id: None,
            ontology_id: None,
        },
        query: None,
        limit: 1,
        after,
    }
}

async fn provision(
    database: &Database,
    reader: &RevokingReader,
    tenant: &str,
) -> Result<()> {
    reader
        .upsert_relationship("tenant", tenant, "member", "user", "alice")
        .await?;
    let mut tx = database.tenant(tenant).await?;
    for (event, at) in [("first", 1.0_f64), ("last", 3.0)] {
        let id = format!("{tenant}/{event}");
        reader
            .upsert_relationship("event", &id, "parent", "tenant", tenant)
            .await?;
        reader
            .upsert_relationship("event", &id, "reader", "user", "alice")
            .await?;
        sqlx::query(
            "INSERT INTO eskg_events VALUES($1,$2,'mail',to_timestamp($3),$4)",
        )
        .bind(tenant)
        .bind(event)
        .bind(at)
        .bind(serde_json::json!({"source_metadata":{"title":tenant}}))
        .execute(&mut *tx)
        .await?;
    }
    sqlx::query("INSERT INTO auth_policies(tenant_id,id,content) VALUES ($1,'gate','permit(principal,action,resource);')")
        .bind(tenant).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(())
}

async fn exercise(
    database: &Database,
    search: &SearchService,
    reader: &RevokingReader,
    tenant: &str,
) -> Result<()> {
    let context = QueryContext::default();
    let before = search
        .evidence(tenant, "alice", &context, request(None))
        .await?;
    ensure!(
        matches!(before.items.as_slice(), [item] if item.event_id == "first" && item.title == tenant)
    );
    let cursor = before
        .after
        .as_deref()
        .context("missing evidence continuation")?;

    let mut tx = database.tenant(tenant).await?;
    sqlx::query("INSERT INTO eskg_events SELECT $1,'hidden-'||i,'mail',to_timestamp(2),
           jsonb_build_object('source_metadata',jsonb_build_object('title','restricted'))
           FROM generate_series(1,$2) AS i")
        .bind(tenant).bind(if tenant == "tenant0" { 257_i32 } else { 33 })
        .execute(&mut *tx).await?;
    let distinct_tenants: i64 = sqlx::query_scalar(
        "SELECT count(DISTINCT tenant_id) FROM eskg_events",
    )
    .fetch_one(&mut *tx)
    .await?;
    ensure!(distinct_tenants == 1);
    tx.commit().await?;
    let after = search
        .evidence(tenant, "alice", &context, request(None))
        .await?;
    ensure!(
        serde_json::to_value(&before.items)? ==
            serde_json::to_value(&after.items)?
    );
    ensure!(
        after.after.is_some() &&
            before.warnings == after.warnings &&
            before.engine == after.engine
    );
    let next = search
        .evidence(tenant, "alice", &context, request(Some(cursor)))
        .await?;
    ensure!(
        matches!(next.items.as_slice(), [item] if item.event_id == "last" && item.title == tenant)
    );
    ensure!(next.after.is_none());

    reader.withdraw.store(true, Ordering::Release);
    ensure!(
        search
            .evidence(tenant, "alice", &context, request(None))
            .await
            .is_err()
    );
    ensure!(!reader.withdraw.load(Ordering::Acquire));
    ensure!(
        search
            .evidence(tenant, "alice", &context, request(Some(cursor)))
            .await
            .is_err()
    );
    let latest = search
        .evidence(tenant, "alice", &context, request(None))
        .await?;
    ensure!(
        matches!(latest.items.as_slice(), [item] if item.event_id == "last")
    );
    ensure!(latest.after.is_none());

    let mut tx = database.tenant(tenant).await?;
    let updated = sqlx::query("UPDATE auth_policies SET content='forbid(principal,action,resource);' WHERE tenant_id=$1 AND id='gate'")
        .bind(tenant).execute(&mut *tx).await?;
    ensure!(updated.rows_affected() == 1);
    tx.commit().await?;
    let forbidden = search
        .evidence(tenant, "alice", &context, request(None))
        .await?;
    ensure!(forbidden.items.is_empty() && forbidden.after.is_none());
    Ok(())
}

#[tokio::test]
async fn evidence_obeys_live_spicedb_and_cedar_in_ten_tenants() -> Result<()> {
    let postgres = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        postgres.get_host().await?,
        postgres.get_host_port_ipv4(5432).await?
    ))
    .await?;
    let mut tx = database.tenant("tenant0").await?;
    sqlx::query("CREATE TABLE eskg_events(tenant_id text,event_id text,event_type text,event_time timestamptz,properties jsonb)").execute(&mut *tx).await?;
    sqlx::raw_sql(
        "ALTER TABLE eskg_events ENABLE ROW LEVEL SECURITY;
         ALTER TABLE eskg_events FORCE ROW LEVEL SECURITY;
         CREATE POLICY event_tenant ON eskg_events
         USING (tenant_id=current_setting('app.tenant_id',true))
         WITH CHECK (tenant_id=current_setting('app.tenant_id',true));",
    )
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    let spice = GenericImage::new("authzed/spicedb", "v1.56.2")
        .with_exposed_port(50051.tcp())
        .with_wait_for(WaitFor::message_on_stderr(
            "grpc server started serving",
        ))
        .with_cmd([
            "serve",
            "--grpc-preshared-key=test_key",
            "--datastore-engine=memory",
            "--telemetry-endpoint=",
            "--skip-release-check",
        ])
        .start()
        .await?;
    let endpoint = format!(
        "http://{}:{}",
        spice.get_host().await?,
        spice.get_host_port_ipv4(50051).await?
    );
    let config = LothConfig::new(endpoint, "test_key").with_zed_schema(
        TextSource::from_inline(include_str!(
            "../../../../../schemas/spicedb/schema.zed"
        )),
    );
    let (engine, _) = LothEngine::from_config(
        config,
        EngineSettings {
            schema_mode: SchemaMode::ApplyIfDifferent,
            enable_replication_fail_closed: false,
        },
    )
    .await?;
    let reader = Arc::new(RevokingReader {
        authority: AuthService::new(
            Arc::new(engine),
            GaladrilAuthContext,
            Arc::new(PgIamStore::new(database.clone())),
            Arc::new(PgUploads(database.clone())),
        ),
        withdraw: AtomicBool::new(false),
    });
    let search = SearchService::new(
        Arc::new(PgEntityStateStore::new(database.clone())),
        Arc::new(PgSearchStore::new(database.clone())),
        Arc::new(Chronology),
        Arc::clone(&reader) as Arc<dyn Authorization>,
    );
    for index in 0..10 {
        provision(&database, &reader, &format!("tenant{index}")).await?;
    }
    for index in 0..10 {
        exercise(&database, &search, &reader, &format!("tenant{index}"))
            .await?;
    }
    Ok(())
}
