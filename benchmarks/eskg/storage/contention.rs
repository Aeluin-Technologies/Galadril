//! Negative control for a same-tenant, unrelated stalled publication.

use std::time::Instant;

use anyhow::{Result, ensure};
use serde_json::{Value, json};
use sqlx::PgConnection;
use sqlx::postgres::PgConnectOptions;
use tokio::sync::Semaphore;

use crate::fixture::{connect, tenant};

#[derive(Clone, Copy)]
pub(super) enum Control {
    Alone,
    Tenant,
    Domain,
}

#[derive(PartialEq)]
pub(super) enum Visible {
    Blocked,
    Published {
        first: String,
        continuation: String,
        historical: Vec<String>,
        remaining: Vec<String>,
        progress: i64,
    },
}

impl Visible {
    pub(super) fn published() -> Self {
        Self::Published {
            first: "v3".into(),
            continuation: "v3".into(),
            historical: vec!["v2".into(), "v1".into()],
            remaining: vec!["v2".into(), "v1".into()],
            progress: 3,
        }
    }
}

pub(super) struct Observation {
    pub(super) visible: Visible,
    pub(super) metrics: Value,
}

async fn lock(conn: &mut PgConnection, key: &str) -> Result<(), sqlx::Error> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1,713059))")
        .bind(key)
        .execute(conn)
        .await?;
    Ok(())
}

async fn read(conn: &mut PgConnection) -> Result<Visible> {
    let mut tx = tenant(conn, "publication").await?;
    let first: String = sqlx::query_scalar(
        "SELECT event_id FROM eskg_events WHERE event_type='visible' ORDER BY event_id DESC LIMIT 1"
    ).fetch_one(&mut *tx).await?;
    let remaining = sqlx::query_scalar(
        "SELECT event_id FROM eskg_events WHERE event_type='visible'
         AND event_id < $1 ORDER BY event_id DESC LIMIT 2",
    )
    .bind(&first)
    .fetch_all(&mut *tx)
    .await?;
    let historical = sqlx::query_scalar(
        "SELECT event_id FROM eskg_events WHERE event_type='visible'
         AND ingested_at <= '2024-01-02 UTC' ORDER BY event_id DESC",
    )
    .fetch_all(&mut *tx)
    .await?;
    let progress = sqlx::query_scalar(
        "SELECT count(*) FROM eskg_events WHERE event_type='visible'",
    )
    .fetch_one(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(Visible::Published {
        continuation: first.clone(),
        first,
        historical,
        remaining,
        progress,
    })
}

pub(super) async fn measure(
    options: &PgConnectOptions,
    control: Control,
) -> Result<Observation> {
    let mut writer = connect(options).await?;
    let mut setup = tenant(&mut writer, "publication").await?;
    sqlx::raw_sql(
        "DELETE FROM eskg_events WHERE tenant_id='publication';
         INSERT INTO eskg_events (tenant_id,event_id,event_type,event_time,ingested_at) VALUES
          ('publication','v1','visible','2024-01-01 UTC','2024-01-01 UTC'),
          ('publication','v2','visible','2024-01-01 UTC','2024-01-02 UTC')"
    ).execute(&mut *setup).await?;
    setup.commit().await?;

    let mut holder = connect(options).await?;
    let hidden_slots = Semaphore::new(1);
    let visible_slots = Semaphore::new(1);
    let stalled = if matches!(control, Control::Alone) {
        None
    } else {
        let permit = hidden_slots.try_acquire()?;
        ensure!(hidden_slots.try_acquire().is_err());
        let mut hidden = tenant(&mut holder, "publication").await?;
        let key = if matches!(control, Control::Domain) {
            "publication/hidden"
        } else {
            "publication"
        };
        lock(&mut hidden, key).await?;
        sqlx::query(
            "INSERT INTO eskg_events (tenant_id,event_id,event_type,event_time,ingested_at)
             VALUES ('publication','h1','hidden','2024-01-01 UTC','2024-01-03 UTC')"
        ).execute(&mut *hidden).await?;
        Some((hidden, permit))
    };

    let _admitted = visible_slots.try_acquire()?;
    let mut tx = tenant(&mut writer, "publication").await?;
    sqlx::query("SET LOCAL lock_timeout='150ms'")
        .execute(&mut *tx)
        .await?;
    let key = if matches!(control, Control::Tenant) {
        "publication"
    } else {
        "publication/visible"
    };
    let start = Instant::now();
    let result = lock(&mut tx, key).await;
    let wait = start.elapsed().as_nanos();
    let service = Instant::now();
    let visible = match result {
        Err(sqlx::Error::Database(error))
            if error.code().as_deref() == Some("55P03") =>
        {
            tx.rollback().await?;
            Visible::Blocked
        },
        Err(error) => return Err(error.into()),
        Ok(()) => {
            sqlx::query(
                "INSERT INTO eskg_events (tenant_id,event_id,event_type,event_time,ingested_at)
                 VALUES ('publication','v3','visible','2024-01-01 UTC','2024-01-03 UTC')"
            ).execute(&mut *tx).await?;
            tx.commit().await?;
            read(&mut writer).await?
        },
    };
    let metrics = json!({
        "lock_roundtrip_ns": wait, "post_lock_ns": service.elapsed().as_nanos(),
        "timeout_55P03": visible == Visible::Blocked, "retries": 0,
        "stalled_and_saturated": stalled.is_some()
    });
    if let Some((hidden, _permit)) = stalled {
        hidden.rollback().await?;
    }
    Ok(Observation { visible, metrics })
}
