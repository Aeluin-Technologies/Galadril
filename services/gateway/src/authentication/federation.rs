//! Opt-in federation membership reconciliation without external administrator
//! grants.

use std::sync::Arc;

use anyhow::{Result, ensure};
use serde_json::Value;
use sqlx::postgres::{PgAdvisoryLock, PgAdvisoryLockKey};
use sqlx::{Connection as _, PgPool, Postgres, Transaction};

use crate::domain::federation::FederationConfig;

#[async_trait::async_trait]
pub trait MembershipWriter: Send + Sync {
    /// Updates only a tenant-qualified role member relation, never
    /// administrators.
    async fn role_membership(
        &self,
        tenant: &str,
        user: &str,
        role: &str,
        enabled: bool,
    ) -> Result<()>;
    /// Adds the canonical member relation required for delegated resource
    /// access.
    async fn tenant_membership(&self, tenant: &str, user: &str) -> Result<()>;
}

/// Reads only secret-free mapping configuration through an existing RLS
/// transaction.
pub async fn configurations(
    transaction: &mut Transaction<'_, Postgres>,
    tenant: &str,
) -> Result<Vec<FederationConfig>> {
    let values: Vec<Value> = sqlx::query_scalar("SELECT configuration FROM sso_role_sync_configs WHERE tenant_id=$1 ORDER BY connection_id LIMIT 64")
        .bind(tenant).fetch_all(&mut **transaction).await?;
    values
        .into_iter()
        .map(|value| serde_json::from_value(value).map_err(Into::into))
        .collect()
}

/// Requires explicit tenant opt-in and existing roles before publishing
/// mappings.
pub async fn configure(
    transaction: &mut Transaction<'_, Postgres>,
    tenant: &str,
    config: &FederationConfig,
) -> Result<()> {
    config.validate()?;
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1,713059))")
        .bind(tenant)
        .execute(&mut **transaction)
        .await?;
    let lock = serde_json::to_string(&(tenant, &config.connection_id))?;
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1,921743))")
        .bind(lock)
        .execute(&mut **transaction)
        .await?;
    let enabled: bool = sqlx::query_scalar("SELECT EXISTS(SELECT FROM sso_tenant_settings WHERE tenant_id=$1 AND permission_import)").bind(tenant).fetch_one(&mut **transaction).await?;
    ensure!(
        !config.enabled || enabled,
        "Enable permission import for this organization before enabling role synchronization"
    );
    let connection: bool = sqlx::query_scalar("SELECT EXISTS(SELECT FROM sso_connections WHERE tenant_id=$1 AND connection_id=$2 AND enabled)").bind(tenant).bind(&config.connection_id).fetch_one(&mut **transaction).await?;
    ensure!(
        connection,
        "Choose an active sign-in connection belonging to this organization"
    );
    if !config.mappings.is_empty() {
        let names: Vec<_> = config
            .mappings
            .iter()
            .map(|mapping| mapping.role_name.as_str())
            .collect();
        let all_roles_active: bool = sqlx::query_scalar(
            r#"
            SELECT NOT EXISTS (
                SELECT FROM unnest($2::text[]) AS requested(role_name)
                WHERE NOT EXISTS (
                    SELECT FROM iam_roles AS role
                    WHERE role.tenant_id = $1 AND role.role_name = requested.role_name
                      AND role.deleted_at IS NULL
                )
            )
            "#,
        )
        .bind(tenant)
        .bind(names)
        .fetch_one(&mut **transaction)
        .await?;
        ensure!(
            all_roles_active,
            "Create the selected organization role before mapping an external group"
        );
    }
    sqlx::query("INSERT INTO sso_role_sync_configs(tenant_id,connection_id,configuration) VALUES($1,$2,$3) ON CONFLICT(tenant_id,connection_id) DO UPDATE SET configuration=EXCLUDED.configuration,updated_at=now()")
        .bind(tenant).bind(&config.connection_id).bind(serde_json::to_value(config)?).execute(&mut **transaction).await?;
    Ok(())
}

/// Reconciles imported sources while preserving independent manual
/// assignments.
pub async fn synchronize(
    pool: &PgPool,
    writer: Option<&Arc<dyn MembershipWriter>>,
    tenant: &str,
    user: &str,
    connection: &str,
    profile: &Value,
) -> Result<()> {
    let mut database_connection = pool.acquire().await?;
    let key: i64 = sqlx::query_scalar("SELECT hashtextextended($1,713059)")
        .bind(tenant)
        .fetch_one(&mut *database_connection)
        .await?;
    // SQLx releases this session lock on cancellation and pool return. Keeping
    // it across commit serializes role deletion against external projection.
    let lock = PgAdvisoryLock::with_key(PgAdvisoryLockKey::BigInt(key));
    let mut database_connection = lock.acquire(database_connection).await?;
    let mut transaction = database_connection.begin().await?;
    sqlx::query("SELECT set_config('app.tenant_id',$1,true)")
        .bind(tenant)
        .execute(&mut *transaction)
        .await?;
    let lock = serde_json::to_string(&(tenant, connection))?;
    sqlx::query(
        "SELECT pg_advisory_xact_lock_shared(hashtextextended($1,921743))",
    )
    .bind(lock)
    .execute(&mut *transaction)
    .await?;
    let config: Option<Value> = sqlx::query_scalar("SELECT configuration FROM sso_role_sync_configs WHERE tenant_id=$1 AND connection_id=$2").bind(tenant).bind(connection).fetch_optional(&mut *transaction).await?;
    let Some(config) = config else {
        transaction.commit().await?;
        return Ok(());
    };
    let config: FederationConfig = serde_json::from_value(config)?;
    let enabled: bool = sqlx::query_scalar("SELECT EXISTS(SELECT FROM sso_tenant_settings WHERE tenant_id=$1 AND permission_import)").bind(tenant).fetch_one(&mut *transaction).await?;
    // Pausing import preserves prior approval; removing groups explicitly
    // revokes.
    if !config.enabled || !enabled {
        transaction.commit().await?;
        return Ok(());
    }
    let desired = config.desired_roles(profile)?;
    let writer = writer.ok_or_else(|| {
        anyhow::anyhow!(
            "Identity-provider role synchronization is not available"
        )
    })?;
    let lock = serde_json::to_string(&(tenant, user))?;
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1,921744))")
        .bind(lock)
        .execute(&mut *transaction)
        .await?;
    // Revocation precedes persistence; dependency failure cannot retain
    // revoked access.
    sqlx::query("DELETE FROM iam_federated_role_assignments WHERE tenant_id=$1 AND user_id=$2 AND connection_id=$3 AND NOT(role_name=ANY($4))").bind(tenant).bind(user).bind(connection).bind(&desired).execute(&mut *transaction).await?;
    let revoked: Vec<String> = sqlx::query_scalar("DELETE FROM iam_user_roles r WHERE tenant_id=$1 AND user_id=$2 AND NOT manual AND NOT EXISTS(SELECT FROM iam_federated_role_assignments f WHERE f.tenant_id=r.tenant_id AND f.user_id=r.user_id AND f.role_name=r.role_name) RETURNING role_name").bind(tenant).bind(user).fetch_all(&mut *transaction).await?;
    for role in &revoked {
        writer.role_membership(tenant, user, role, false).await?;
    }
    for role in &desired {
        let current: bool = sqlx::query_scalar("SELECT EXISTS(SELECT FROM iam_roles WHERE tenant_id=$1 AND role_name=$2 AND deleted_at IS NULL)").bind(tenant).bind(role).fetch_one(&mut *transaction).await?;
        ensure!(
            current,
            "A mapped role was removed; ask an organization administrator to update the mapping"
        );
        sqlx::query("INSERT INTO iam_user_roles(tenant_id,user_id,role_name,manual) VALUES($1,$2,$3,false) ON CONFLICT DO NOTHING").bind(tenant).bind(user).bind(role).execute(&mut *transaction).await?;
        sqlx::query("INSERT INTO iam_federated_role_assignments(tenant_id,user_id,connection_id,role_name) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING").bind(tenant).bind(user).bind(connection).bind(role).execute(&mut *transaction).await?;
    }
    transaction.commit().await?;
    for role in &desired {
        writer.role_membership(tenant, user, role, true).await?;
    }
    let current = async {
        let mut transaction = database_connection.begin().await?;
        sqlx::query("SELECT set_config('app.tenant_id',$1,true)")
            .bind(tenant)
            .execute(&mut *transaction)
            .await?;
        let roles: Vec<String> = sqlx::query_scalar("SELECT a.role_name FROM iam_user_roles a JOIN iam_roles r USING(tenant_id,role_name) JOIN iam_users u USING(tenant_id,user_id) WHERE a.tenant_id=$1 AND a.user_id=$2 AND a.role_name=ANY($3) AND r.deleted_at IS NULL AND u.deleted_at IS NULL AND u.is_active")
            .bind(tenant).bind(user).bind(&desired).fetch_all(&mut *transaction).await?;
        transaction.commit().await?;
        Ok::<_, anyhow::Error>(roles)
    }.await;
    let current = match current {
        Ok(current) => current,
        Err(error) => {
            for role in &desired {
                writer.role_membership(tenant, user, role, false).await?;
            }
            return Err(error);
        },
    };
    let mut changed = false;
    for role in &desired {
        if !current.iter().any(|current| current == role) {
            writer.role_membership(tenant, user, role, false).await?;
            changed = true;
        }
    }
    ensure!(
        !changed,
        "Your organization access changed during sign-in; please sign in again"
    );
    database_connection.release_now().await?;
    tracing::info!(
        event.name = "authentication.federation.roles_synchronized",
        assigned = desired.len(),
        revoked = revoked.len(),
        "provider role mappings reconciled"
    );
    Ok(())
}
