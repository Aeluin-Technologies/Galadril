//! Equivalent incidence lookups on a bounded bipartite graph.

use std::time::Instant;

use anyhow::{Result, ensure};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::{AssertSqlSafe, PgConnection};

use crate::fixture::tenant;

const DEGREE: u8 = 32;
const TENANTS: u8 = 10;

pub(super) async fn seed(conn: &mut PgConnection) -> Result<()> {
    for scope in 0..TENANTS {
        let id = format!("scope{scope}");
        let mut tx = tenant(conn, &id).await?;
        sqlx::query(
            "INSERT INTO eskg_events (tenant_id,event_id,event_time,event_type)
             SELECT $1,'event'||i, TIMESTAMPTZ '2024-01-01 UTC' + i * INTERVAL '1 second','observation'
             FROM generate_series(1,$2::integer) AS i"
        ).bind(&id).bind(i32::from(DEGREE)).execute(&mut *tx).await?;
        sqlx::query(
            "INSERT INTO entity_states (tenant_id,entity_id,event_id,event_time,state_type,state_value)
             SELECT tenant_id,participant,event_id,event_time,'observation','{}'
             FROM eskg_events CROSS JOIN LATERAL
                (VALUES ('root'),(replace(event_id,'event','leaf'))) AS ids(participant)
             WHERE tenant_id=$1"
        ).bind(&id).execute(&mut *tx).await?;

        // AGE CREATE requires literal Cypher. Only bounded integer loop
        // counters vary.
        sqlx::query(AssertSqlSafe(format!(
            "SELECT * FROM cypher('storage_fixture', $$
             CREATE (:Entity {{tenant_id:'scope{scope}',id:'root'}}) $$) AS (v agtype)"
        ))).execute(&mut *tx).await?;
        for i in 1..=DEGREE {
            sqlx::query(AssertSqlSafe(format!(
                "SELECT * FROM cypher('storage_fixture', $$
                 MATCH (r:Entity {{tenant_id:'scope{scope}',id:'root'}})
                 CREATE (r)-[:APPEARS_IN {{tenant_id:'scope{scope}'}}]->
                   (:Event {{tenant_id:'scope{scope}',id:'event{i}',timestamp:{i}}})
                   <-[:APPEARS_IN {{tenant_id:'scope{scope}'}}]-
                   (:Entity {{tenant_id:'scope{scope}',id:'leaf{i}'}})
                 $$) AS (v agtype)"
            ))).execute(&mut *tx).await?;
        }
        tx.commit().await?;
    }
    sqlx::raw_sql(
        "ANALYZE public.eskg_events; ANALYZE public.entity_states;
        ANALYZE storage_fixture.\"Entity\"; ANALYZE storage_fixture.\"Event\";
        ANALYZE storage_fixture.\"APPEARS_IN\"",
    )
    .execute(conn)
    .await?;
    Ok(())
}

const POINT: &str = "SELECT event_id::text FROM eskg_events
    WHERE tenant_id='scope0' AND event_id='event1'
    AND event_time=TIMESTAMPTZ '2024-01-01 00:00:01 UTC'";
const ONE: &str = "SELECT event_id::text FROM entity_states
    WHERE tenant_id='scope0' AND entity_id='root'
    AND event_time <= TIMESTAMPTZ '2024-01-01 00:00:16 UTC' ORDER BY event_id COLLATE \"C\"";
const TWO: &str = "SELECT b.entity_id::text FROM entity_states a
    JOIN entity_states b USING (tenant_id,event_id,event_time)
    WHERE a.tenant_id='scope0' AND a.entity_id='root' AND b.entity_id<>'root'
    AND a.event_time <= TIMESTAMPTZ '2024-01-01 00:00:16 UTC' ORDER BY b.entity_id COLLATE \"C\"";
const AGE_ONE: &str = "SELECT agtype_to_jsonb(v) #>> '{}' AS found
    FROM cypher('storage_fixture', $$
      MATCH (:Entity {tenant_id:'scope0',id:'root'})-[:APPEARS_IN {tenant_id:'scope0'}]->
        (e:Event {tenant_id:'scope0'}) WHERE e.timestamp <= 16 RETURN e.id
    $$) AS (v agtype) ORDER BY 1";
const AGE_TWO: &str = "SELECT agtype_to_jsonb(v) #>> '{}' AS found
    FROM cypher('storage_fixture', $$
      MATCH (:Entity {tenant_id:'scope0',id:'root'})-[:APPEARS_IN {tenant_id:'scope0'}]->
        (e:Event {tenant_id:'scope0'})<-[:APPEARS_IN {tenant_id:'scope0'}]-
        (l:Entity {tenant_id:'scope0'})
      WHERE e.timestamp <= 16 AND l.id <> 'root' RETURN l.id
    $$) AS (v agtype) ORDER BY 1";

pub(super) async fn measure(conn: &mut PgConnection) -> Result<Value> {
    let mut tx = tenant(conn, "scope0").await?;
    let mut results = serde_json::Map::new();
    results.insert("tenants".into(), json!(TENANTS));
    results.insert("events_per_tenant".into(), json!(DEGREE));
    for (name, query, prefix, count) in [
        ("event_point", POINT, "event", 1),
        ("one_sql", ONE, "event", 16),
        ("one_age", AGE_ONE, "event", 16),
        ("two_sql", TWO, "leaf", 16),
        ("two_age", AGE_TWO, "leaf", 16),
    ] {
        let mut expected = (1..=count)
            .map(|i| format!("{prefix}{i}"))
            .collect::<Vec<_>>();
        expected.sort();
        let mut samples = Vec::new();
        for _ in 0..=100 {
            let start = Instant::now();
            let rows: Vec<String> =
                sqlx::query_scalar(query).fetch_all(&mut *tx).await?;
            samples.push(u64::try_from(start.elapsed().as_nanos())?);
            ensure!(rows == expected, "{name} diverged from incidence oracle");
        }
        let plan: Value = sqlx::query_scalar(AssertSqlSafe(format!(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query}"
        )))
        .fetch_one(&mut *tx)
        .await?;
        let (first, warm) = samples
            .split_first()
            .ok_or_else(|| anyhow::anyhow!("no samples"))?;
        let mut ranked = warm.to_vec();
        ranked.sort_unstable();
        results.insert(name.into(), json!({
            "rows": count, "sha256": format!("{:x}", Sha256::digest(serde_json::to_vec(&expected)?)),
            "first_ns": first, "warm_ns": warm,
            "p50_ns": ranked.get(49), "p95_ns": ranked.get(94), "p99_ns": ranked.get(98),
            "plan": plan,
        }));
    }
    tx.commit().await?;
    Ok(Value::Object(results))
}
