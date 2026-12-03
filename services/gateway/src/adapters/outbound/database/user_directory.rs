//! PostgreSQL implementation of the UserDirectory port.

use anyhow::{Context, Result};

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::user_directory::{UserDirectory, UserStatus};

pub struct PgUserDirectory {
    database: Database,
}

impl PgUserDirectory {
    /// Creates a directory over the shared RLS-aware database pool.
    pub fn new(database: Database) -> Self {
        Self { database }
    }
}

#[async_trait::async_trait]
impl UserDirectory for PgUserDirectory {
    /// Reads one user state through a transaction-local tenant context.
    async fn get_user_status(
        &self,
        tenant_id: &str,
        user_id: &str,
    ) -> Result<UserStatus> {
        let mut tx = self.database.tenant(tenant_id).await?;
        let is_active: Option<bool> = sqlx::query_scalar(
            r#"
            SELECT is_active
            FROM iam_users
            WHERE tenant_id = $1 AND user_id = $2 AND deleted_at IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(user_id)
        .fetch_optional(&mut *tx)
        .await
        .context("Failed to query user directory")?;
        tx.commit()
            .await
            .context("Failed to commit user directory read")?;

        Ok(match is_active {
            Some(true) => UserStatus::Active,
            Some(false) => UserStatus::Disabled,
            None => UserStatus::NotFound,
        })
    }
}
