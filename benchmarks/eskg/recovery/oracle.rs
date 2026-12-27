//! Reconstruct every expected projection independently from the seed.

use anyhow::{Result, ensure};
use eskg_storage_fixture::tenant;
use serde_json::{Value, json};
use sqlx::{AssertSqlSafe, PgConnection};

use crate::effect::Case;

pub(super) async fn committed(
    conn: &mut PgConnection,
    case: Case,
) -> Result<bool> {
    let (marker, has_xid, result): (bool,bool,Option<Value>) = sqlx::query_as(
        "SELECT sink_effect_committed, effect_marker_xid IS NOT NULL, effect_result
         FROM pipeline_executions WHERE idempotency_key=$1 AND tenant_id=$2
          AND sink_admission_sha256=sha256(convert_to($3,'UTF8'))
          AND publication_revision='r1' AND attempt=1 AND status='running'
          AND lease_token='00000000-0000-0000-0000-000000000001'"
    ).bind(case.key()).bind(case.tenant()).bind(case.admission()).fetch_one(conn).await?;
    ensure!(has_xid == marker);
    ensure!(result == marker.then(|| json!({"rows": case.rows()})));
    Ok(marker)
}

pub(super) async fn inspect(
    conn: &mut PgConnection,
    case: Case,
    published: bool,
) -> Result<()> {
    ensure!(committed(conn, case).await? == published);
    let count = if published {
        i32::from(case.seed % 10) + 2
    } else {
        0
    };
    let mut expected = (1..=count)
        .map(|i| {
            (
                format!("effect{}/{i}", case.seed / 10),
                json!({"ordinal":i}),
            )
        })
        .collect::<Vec<_>>();
    expected.sort_by(|a, b| a.0.cmp(&b.0));
    // Include malformed rows in the result. A wrong type or time yields a
    // mismatch.
    for query in [
        "SELECT event_id::text, CASE WHEN event_type='capture'
           AND event_time='2024-01-01 UTC' THEN properties ELSE '{}'::jsonb END
         FROM eskg_events WHERE starts_with(event_id,$1) ORDER BY event_id COLLATE \"C\"",
        "SELECT event_id::text, CASE WHEN entity_id='root' AND state_type='observation'
           AND event_time='2024-01-01 UTC' AND geom IS NULL THEN state_value ELSE '{}'::jsonb END
         FROM entity_states WHERE starts_with(event_id,$1) ORDER BY event_id COLLATE \"C\"",
        "SELECT object_id::text, CASE WHEN attempts=0 AND jsonb_array_length(tuples_json)=1
           THEN tuples_json->0 ELSE '{}'::jsonb END
         FROM authz_outbox WHERE starts_with(object_id,$1) ORDER BY object_id COLLATE \"C\"",
    ] {
        let actual: Vec<(String,Value)> = sqlx::query_as(query).bind(case.prefix())
            .fetch_all(&mut *conn).await?;
        ensure!(actual == expected, "relational projection mismatch");
    }
    let vertices: Vec<(String, Value)> =
        sqlx::query_as(AssertSqlSafe(format!(
            "SELECT agtype_to_jsonb(id) #>> '{{}}', agtype_to_jsonb(n)
         FROM cypher('storage_fixture', $$
           MATCH (e:Event {{tenant_id:'{}'}}) RETURN e.id,{{ordinal:e.ordinal}}
         $$) AS (id agtype,n agtype)
         WHERE starts_with(agtype_to_jsonb(id) #>> '{{}}',$1)
         ORDER BY (agtype_to_jsonb(id) #>> '{{}}') COLLATE \"C\"",
            case.tenant()
        )))
        .bind(case.prefix())
        .fetch_all(conn)
        .await?;
    ensure!(vertices == expected, "AGE projection mismatch");
    Ok(())
}

pub(super) async fn recheck(conn: &mut PgConnection) -> Result<()> {
    for seed in 0..100 {
        let case = Case::new(seed)?;
        let mut tx = tenant(conn, &case.tenant()).await?;
        inspect(&mut tx, case, true).await?;
        tx.commit().await?;
    }
    Ok(())
}
