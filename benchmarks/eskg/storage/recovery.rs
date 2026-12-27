//! Disconnect a private writer on either side of the existing sink commit.

use std::time::Instant;

use anyhow::{Result, ensure};
use serde_json::{Value, json};
use sqlx::postgres::PgConnectOptions;
use sqlx::{Connection, PgConnection};

use crate::fixture::{connect, tenant};

const MARK: &str = "SELECT public.vision_begin_sink_effect(
    'probe','00000000-0000-0000-0000-000000000001','receipt','r1',$1,sha256($2::bytea))";
const ADMISSION: &[u8] = b"storage-receipt-v1";

async fn mark(
    conn: &mut PgConnection,
    attempt: i32,
    admission: &[u8],
) -> Result<bool> {
    Ok(sqlx::query_scalar(MARK)
        .bind(attempt)
        .bind(admission)
        .fetch_one(conn)
        .await?)
}

async fn inspect(conn: &mut PgConnection, expected: i64) -> Result<()> {
    let mut tx = tenant(conn, "receipt").await?;
    let counts: (i64,i64,i64,i64) = sqlx::query_as(
        "SELECT
          (SELECT count(*) FROM eskg_events WHERE event_id='effect'),
          (SELECT count(*) FROM authz_outbox WHERE object_id='effect'),
          (SELECT count(*) FROM pipeline_executions WHERE idempotency_key='probe'
             AND sink_effect_committed AND effect_marker_xid IS NOT NULL
             AND effect_result='{\"rows\":1}'::jsonb),
          (SELECT count(*) FROM cypher('storage_fixture', $$
             MATCH (e:Event {id:'effect',tenant_id:'receipt'}) RETURN e.id
           $$) AS (v agtype))"
    ).fetch_one(&mut *tx).await?;
    ensure!(
        counts == (expected, expected, expected, expected),
        "incomplete effect"
    );
    tx.commit().await?;
    Ok(())
}

pub(super) async fn measure(
    options: &PgConnectOptions,
    observer: &mut PgConnection,
) -> Result<Value> {
    let mut tx = tenant(observer, "receipt").await?;
    sqlx::query(
        "INSERT INTO pipeline_executions
          (idempotency_key,command_id,correlation_id,tenant_id,pipeline,step,status,attempt,
           lease_expires_at,publication_revision,lease_token,sink_admission_sha256)
         VALUES ('probe','write','correlation','receipt','baseline','effect','running',1,
          now()+INTERVAL '5 minutes','r1','00000000-0000-0000-0000-000000000001',sha256($1::bytea))"
    ).bind(ADMISSION).execute(&mut *tx).await?;
    ensure!(!mark(&mut tx, 2, ADMISSION).await?);
    ensure!(!mark(&mut tx, 1, b"wrong").await?);
    tx.commit().await?;

    let mut evidence = serde_json::Map::new();
    for commit in [false, true] {
        let mut writer = connect(options).await?;
        let start = Instant::now();
        // Manual BEGIN prevents the transaction guard from sending ROLLBACK
        // before disconnect.
        sqlx::raw_sql("BEGIN; SET LOCAL app.tenant_id = 'receipt'")
            .execute(&mut writer)
            .await?;
        ensure!(mark(&mut writer, 1, ADMISSION).await?);
        sqlx::raw_sql(
            "INSERT INTO eskg_events (tenant_id,event_id,event_type,event_time)
                VALUES ('receipt','effect','probe','2024-01-01 UTC');
             SELECT * FROM cypher('storage_fixture', $$
                CREATE (:Event {tenant_id:'receipt',id:'effect'}) $$) AS (v agtype);
             INSERT INTO authz_outbox (tenant_id,object_id,tuples_json)
                VALUES ('receipt','effect','[]')"
        ).execute(&mut writer).await?;
        let recorded: bool = sqlx::query_scalar(
            "SELECT public.vision_record_effect_result(
               'probe','00000000-0000-0000-0000-000000000001','receipt','r1',1,
               sha256($1::bytea),'{\"rows\":1}'::jsonb)",
        )
        .bind(ADMISSION)
        .fetch_one(&mut writer)
        .await?;
        ensure!(recorded);
        let stage_ns = start.elapsed().as_nanos();
        inspect(observer, 0).await?;
        let finish = Instant::now();
        if commit {
            sqlx::query("COMMIT").execute(&mut writer).await?;
        }
        writer.close().await?;
        let finish_ns = finish.elapsed().as_nanos();
        let reconnect = Instant::now();
        let mut retry = connect(options).await?;
        inspect(&mut retry, i64::from(commit)).await?;
        let mut check = tenant(&mut retry, "receipt").await?;
        ensure!(mark(&mut check, 1, ADMISSION).await? != commit);
        check.rollback().await?;
        let label = if commit {
            "after_commit"
        } else {
            "before_commit"
        };
        evidence.insert(
            label.into(),
            json!({
                "stage_ns": stage_ns, "finish_and_disconnect_ns": finish_ns,
                "reconnect_and_check_ns": reconnect.elapsed().as_nanos(),
                "retry_admitted": !commit,
            }),
        );
    }
    inspect(observer, 1).await?;
    Ok(Value::Object(evidence))
}
