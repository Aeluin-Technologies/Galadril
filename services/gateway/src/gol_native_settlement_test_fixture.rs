//! Compose the real Gateway settlement adapter for restart scenarios.

use std::sync::Arc;

use anyhow::Result;
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use testcontainers_modules::testcontainers::{ContainerAsync, ImageExt as _};

use crate::adapters::outbound::database::connection::Database;
use crate::adapters::outbound::database::gol_native_settlements::PgNativeSettlements;
use crate::application::ports::gol_native_settlements::NativeSettlements;

pub(crate) struct NativeSettlementFixture {
    url: String,
    _postgres: ContainerAsync<Postgres>,
}

impl NativeSettlementFixture {
    pub(crate) async fn start() -> Result<Self> {
        let postgres = Postgres::default().with_init_sql(
            b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app';
              GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec(),
        ).with_tag("18.6-alpine").start().await?;
        let url = format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            postgres.get_host().await?,
            postgres.get_host_port_ipv4(5432).await?,
        );
        Ok(Self {
            url,
            _postgres: postgres,
        })
    }

    pub(crate) async fn connect(&self) -> Result<Arc<dyn NativeSettlements>> {
        let database = Database::connect(&self.url).await?;
        database.verify_security().await?;
        Ok(Arc::new(PgNativeSettlements::new(database)))
    }

    pub(crate) async fn expire(
        &self,
        tenant: &str,
        hash: [u8; 32],
    ) -> Result<()> {
        let database = Database::connect(&self.url).await?;
        let mut tx = database.tenant(tenant).await?;
        sqlx::query(
            "UPDATE gol_native_settlements
             SET expires_at = clock_timestamp() - INTERVAL '1 second'
             WHERE request_hash = $1",
        )
        .bind(hash.as_slice())
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(())
    }
}
