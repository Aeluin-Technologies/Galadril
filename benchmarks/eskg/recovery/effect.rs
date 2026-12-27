//! A deterministic synthetic effect under the installed Vision lease.

use anyhow::{Result, ensure};
use sqlx::{AssertSqlSafe, PgConnection};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Cut {
    Locked,
    Marked,
    FirstEvent,
    Events,
    States,
    Graph,
    Outbox,
    Journal,
    ReplyWithheld,
    Acknowledged,
}

#[derive(Clone, Copy)]
pub(super) struct Case {
    pub(super) seed: u8,
}

impl Case {
    pub(super) fn new(seed: u8) -> Result<Self> {
        ensure!(seed < 100);
        Ok(Self { seed })
    }

    pub(super) fn cut(self) -> Cut {
        match self.seed / 10 {
            0 => Cut::Locked,
            1 => Cut::Marked,
            2 => Cut::FirstEvent,
            3 => Cut::Events,
            4 => Cut::States,
            5 => Cut::Graph,
            6 => Cut::Outbox,
            7 => Cut::Journal,
            8 => Cut::ReplyWithheld,
            _ => Cut::Acknowledged,
        }
    }

    pub(super) fn commits(self) -> bool {
        matches!(self.cut(), Cut::ReplyWithheld | Cut::Acknowledged)
    }

    pub(super) fn tenant(self) -> String {
        format!("subject{}", self.seed % 10)
    }

    pub(super) fn key(self) -> String {
        format!("{}/request{}", self.tenant(), self.seed / 10)
    }

    pub(super) fn prefix(self) -> String {
        format!("effect{}/", self.seed / 10)
    }

    pub(super) fn rows(self) -> i32 {
        i32::from(self.seed % 10) + 2
    }

    pub(super) fn admission(self) -> String {
        format!("v1/{}/{}", self.key(), self.rows())
    }

    pub(super) async fn lock(self, conn: &mut PgConnection) -> Result<()> {
        let held: bool = sqlx::query_scalar(
            "SELECT public.vision_lock_execution_fence(
              $1,'00000000-0000-0000-0000-000000000001',$2,'r1',1)",
        )
        .bind(self.key())
        .bind(self.tenant())
        .fetch_one(conn)
        .await?;
        ensure!(held, "lease unavailable");
        Ok(())
    }

    pub(super) async fn mark(
        self,
        conn: &mut PgConnection,
        admission: &str,
    ) -> Result<bool> {
        Ok(sqlx::query_scalar(
            "SELECT public.vision_begin_sink_effect(
              $1,'00000000-0000-0000-0000-000000000001',$2,'r1',1,
              sha256(convert_to($3,'UTF8')))",
        )
        .bind(self.key())
        .bind(self.tenant())
        .bind(admission)
        .fetch_one(conn)
        .await?)
    }

    pub(super) async fn stage(
        self,
        conn: &mut PgConnection,
        stop: Option<Cut>,
    ) -> Result<()> {
        if stop == Some(Cut::Locked) {
            return Ok(());
        }
        ensure!(self.mark(conn, &self.admission()).await?);
        if stop == Some(Cut::Marked) {
            return Ok(());
        }
        self.events(conn, 1, 1).await?;
        if stop == Some(Cut::FirstEvent) {
            return Ok(());
        }
        self.events(conn, 2, self.rows()).await?;
        if stop == Some(Cut::Events) {
            return Ok(());
        }
        sqlx::query(
            "INSERT INTO entity_states
                (tenant_id,entity_id,event_id,event_time,state_type,state_value)
             SELECT tenant_id,'root',event_id,event_time,'observation',properties
             FROM eskg_events WHERE tenant_id=$1 AND starts_with(event_id,$2)"
        ).bind(self.tenant()).bind(self.prefix()).execute(&mut *conn).await?;
        if stop == Some(Cut::States) {
            return Ok(());
        }

        // Literal Cypher varies only by validated numeric case coordinates.
        for index in 1..=self.rows() {
            sqlx::query(AssertSqlSafe(format!(
                "SELECT * FROM cypher('storage_fixture', $$
                  CREATE (:Event {{tenant_id:'{}',id:'{}{index}',ordinal:{index}}})
                 $$) AS (v agtype)", self.tenant(), self.prefix()
            ))).execute(&mut *conn).await?;
        }
        if stop == Some(Cut::Graph) {
            return Ok(());
        }
        sqlx::query(
            "INSERT INTO authz_outbox (tenant_id,object_id,tuples_json)
             SELECT tenant_id,event_id,jsonb_build_array(properties)
             FROM eskg_events WHERE tenant_id=$1 AND starts_with(event_id,$2)",
        )
        .bind(self.tenant())
        .bind(self.prefix())
        .execute(&mut *conn)
        .await?;
        if stop == Some(Cut::Outbox) {
            return Ok(());
        }
        let recorded: bool = sqlx::query_scalar(
            "SELECT public.vision_record_effect_result(
               $1,'00000000-0000-0000-0000-000000000001',$2,'r1',1,
               sha256(convert_to($3,'UTF8')), jsonb_build_object('rows',$4::integer))"
        ).bind(self.key()).bind(self.tenant()).bind(self.admission()).bind(self.rows())
            .fetch_one(conn).await?;
        ensure!(recorded, "journal missing");
        Ok(())
    }

    async fn events(
        self,
        conn: &mut PgConnection,
        first: i32,
        last: i32,
    ) -> Result<()> {
        sqlx::query(
            "INSERT INTO eskg_events (tenant_id,event_id,event_type,event_time,properties)
             SELECT $1,$2::text||i,'capture',TIMESTAMPTZ '2024-01-01 UTC',
               jsonb_build_object('ordinal',i) FROM generate_series($3::integer,$4::integer) AS i"
        ).bind(self.tenant()).bind(self.prefix()).bind(first).bind(last).execute(conn).await?;
        Ok(())
    }
}
