//! Model credential cryptographic scope and post-inference disclosure fences.
use anyhow::{Result, ensure};
use galadril_registry::domain::models::{Authentication, ProviderConnection};
use uuid::Uuid;

use super::super::Database;
use super::fixture::fixture;
use crate::domain::models::CredentialScope;

pub(super) async fn models(database: &Database) -> Result<()> {
    let vault = fixture(database, "first", true)?;
    let mut connection = ProviderConnection {
        id: "generation".into(),
        provider: "example".into(),
        protocol: "openai_chat".into(),
        endpoint: "https://models.example.org/v1".into(),
        auth: Authentication::Bearer,
        credential: Uuid::new_v4().to_string(),
    };
    let scope = CredentialScope::new("tenant_a", false, &connection)?;
    let value = || Some("recorded-credential".to_owned().into());
    let first = vault
        .edit_model_credential(&scope, value(), None, None)
        .await?;
    ensure!(first.revision == 1);
    let lease = vault.open_model_credential(&scope, Uuid::new_v4()).await?;
    for foreign in [
        CredentialScope::new("tenant_b", false, &connection)?,
        CredentialScope::new("tenant_a", true, &connection)?,
    ] {
        ensure!(
            vault
                .open_model_credential(&foreign, Uuid::new_v4())
                .await
                .is_err()
        );
    }
    connection.endpoint = "https://other.example.org/v1".into();
    let changed = CredentialScope::new("tenant_a", false, &connection)?;
    ensure!(
        vault
            .open_model_credential(&changed, Uuid::new_v4())
            .await
            .is_err()
    );
    let second = vault
        .edit_model_credential(&scope, value(), Some(1), None)
        .await?;
    ensure!(second.revision == 2);
    ensure!(
        vault
            .check_model_credential(&scope, lease.handle)
            .await
            .is_err()
    );
    ensure!(
        vault
            .edit_model_credential(&scope, value(), Some(1), None)
            .await
            .is_err()
    );
    let live = vault.open_model_credential(&scope, Uuid::new_v4()).await?;
    vault
        .edit_model_credential(&scope, None, Some(2), None)
        .await?;
    ensure!(
        vault
            .check_model_credential(&scope, live.handle)
            .await
            .is_err()
    );
    ensure!(
        vault
            .open_model_credential(&scope, Uuid::new_v4())
            .await
            .is_err()
    );
    Ok(())
}

pub(super) async fn executions(database: &Database) -> Result<()> {
    use galadril_registry::domain::models::{
        Capability, ModelExecution, Origin,
    };

    use crate::adapters::outbound::database::model_executions::PgModelExecutions;
    use crate::application::ports::models::{
        ModelExecutions, Usage, Workload,
    };
    // Reapplying this migration preserves RLS, grants and existing receipts.
    const HISTORY: &str = include_str!(
        "../../../../../schemas/postgres/gateway_migrations/202612190001_model_executions.sql"
    );
    let store = PgModelExecutions(database.clone());
    let params = crate::domain::models::ExecutionParameters::from_input(
        Capability::Reranking,
        &serde_json::json!({}),
    )?;

    let mut execution = ModelExecution {
        tenant: "tenant_a".into(),
        slot: "search".into(),
        capability: Capability::Reranking,
        origin: Origin::TenantDefault,
        profile_revision: "a".repeat(40),
        execution_id: Uuid::new_v4().to_string(),
        deployment: "rerank".into(),
        model: "cross".into(),
        revision: "one".into(),
        provider: "local".into(),
        adapter: "rerank".into(),
        contract_sha256: "a".repeat(64),
        remote_weights_unverified: false,
    };
    store.reserve(&execution, Workload::Vision).await?;
    sqlx::raw_sql(HISTORY).execute(database.system()).await?;
    ensure!(
        store
            .claim(&execution, Workload::Scribe, &execution, &params)
            .await
            .is_err()
    );
    execution.tenant = "tenant_b".into();
    ensure!(
        store
            .claim(&execution, Workload::Vision, &execution, &params)
            .await
            .is_err()
    );
    execution.tenant = "tenant_a".into();
    let claim =
        || store.claim(&execution, Workload::Vision, &execution, &params);
    let (a, b) = tokio::join!(claim(), claim());
    ensure!(a.is_ok() != b.is_ok());
    store
        .finish(
            &execution,
            Some(&Usage {
                tokens: Some(42),
                cost: Some(0.25),
                currency: Some("EUR".into()),
            }),
        )
        .await?;
    ensure!(store.finish(&execution, None).await.is_err());
    ensure!(store.usage("tenant_b").await?.is_empty());
    let usage = store.usage("tenant_a").await?;
    let Some(row) = usage.first() else {
        anyhow::bail!("Missing model execution")
    };
    ensure!(
        row.get("tokens") == Some(&serde_json::json!(42)) &&
            row.get("requests") == Some(&serde_json::json!(1))
    );
    ledger_scope(database).await?;
    let mut tx = database.tenant("tenant_b").await?;
    ensure!(
        sqlx::query("SELECT purge_model_executions('tenant_a')")
            .execute(&mut *tx)
            .await
            .is_err()
    );
    tx.rollback().await?;
    let mut tx = database.tenant("tenant_a").await?;
    ensure!(sqlx::query("INSERT INTO model_executions (tenant_id, execution_id, workload, admission) VALUES ('tenant_a','abc','vision','{}')").execute(&mut *tx).await.is_err());
    tx.rollback().await?;
    let mut tx = database.tenant("tenant_a").await?;
    let removed: i64 =
        sqlx::query_scalar("SELECT purge_model_executions('tenant_a')")
            .fetch_one(&mut *tx)
            .await?;
    ensure!(removed == 1);
    tx.commit().await?;
    ensure!(store.usage("tenant_a").await?.is_empty());
    Ok(())
}

async fn ledger_scope(database: &Database) -> Result<()> {
    let count = "SELECT count(*) FROM model_executions";
    let visible: i64 = sqlx::query_scalar(count)
        .fetch_one(database.system())
        .await?;
    ensure!(visible == 0);
    let insert = r#"INSERT INTO model_executions(tenant_id, execution_id, workload, admission)
        VALUES ('tenant_b','fixture','vision','{"tenant":"tenant_b","execution_id":"fixture"}')"#;
    ensure!(
        sqlx::query(insert)
            .execute(database.system())
            .await
            .is_err()
    );
    let mut a = database.tenant("tenant_a").await?;
    let mut b = database.tenant("tenant_b").await?;
    let visible: i64 = sqlx::query_scalar(count).fetch_one(&mut *b).await?;
    ensure!(visible == 0);
    sqlx::query(insert).execute(&mut *b).await?;
    let visible: i64 = sqlx::query_scalar(count).fetch_one(&mut *b).await?;
    ensure!(visible == 1);
    b.rollback().await?;
    ensure!(sqlx::query(insert).execute(&mut *a).await.is_err());
    a.rollback().await?;
    let mut tx = database.tenant("tenant_b").await?;
    let visible: i64 = sqlx::query_scalar(count).fetch_one(&mut *tx).await?;
    ensure!(visible == 0);
    tx.commit().await?;
    let visible: i64 = sqlx::query_scalar(count)
        .fetch_one(database.system())
        .await?;
    ensure!(visible == 0);
    Ok(())
}
