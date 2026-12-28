//! Withdraw rights after admission, while SQL mutations are still private.

mod current;
pub mod support;

use std::cell::Cell;
use std::time::Duration;

use anyhow::{Result, ensure};
use eskg_postgres::{
    Action, Authority, Command, Guard, PgJournal, Refused, Rights, Stage,
    State, transact,
};
use eskg_storage_fixture::{connect, start};
use serde_json::json;
use sqlx::{Connection, PgConnection};
use support::{Host, command, proposal, submit};
use tokio::time::timeout;

struct Withdrawal {
    host: Host,
    right: Rights,
    stop: Stage,
    revoked: Cell<bool>,
}

impl Authority for Withdrawal {
    type Permit<'a> = &'a Self;

    fn admit(
        &self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<Self::Permit<'_>, Refused> {
        if self.revoked.get() {
            return Err(Refused);
        }
        self.host.admit(command, action)?;
        Ok(self)
    }
}

impl Guard for &Withdrawal {
    fn check(
        &self,
        right: Rights,
        stage: Stage,
        command: &Command,
        action: Action<'_>,
        state: Option<&State>,
    ) -> bool {
        if self.stop == stage && self.right == right {
            self.revoked.set(true);
        }
        !self.revoked.get() &&
            (&self.host).check(right, stage, command, action, state)
    }
}

// Read all seven relations without tenant predicates. A missing RLS policy
// or a leaked pooled-session setting must fail independently of API checks.
async fn footprint(
    conn: &mut PgConnection,
    command: &Command,
) -> Result<Vec<i64>> {
    let mut tx = conn.begin().await?;
    sqlx::query("SELECT set_config('app.tenant_id',$1,true),set_config('app.eskg_domain',$2,true)")
        .bind(command.scope.tenant.as_str())
        .bind(command.scope.domain.as_str())
        .execute(&mut *tx).await?;
    let query = "SELECT ARRAY[
           (SELECT count(*) FROM eskg.frontier),
           (SELECT count(*) FROM eskg.journal),
           (SELECT count(*) FROM eskg.pending),
           (SELECT count(*) FROM eskg.result),
           (SELECT count(*) FROM eskg.posting),
           (SELECT count(*) FROM eskg.outbox),
           (SELECT count(*) FROM eskg.activation)]";
    let counts = sqlx::query_scalar(query).fetch_one(&mut *tx).await?;
    tx.commit().await?;
    let unscoped: Vec<i64> = sqlx::query_scalar(query).fetch_one(conn).await?;
    ensure!(unscoped == [0; 7]);
    Ok(counts)
}

async fn withdraw(
    conn: &mut PgConnection,
    request: &Command,
    action: Action<'_>,
    stages: &[Stage],
    expected: &[i64; 7],
) -> Result<()> {
    for &stop in stages {
        for right in [Rights::Historical, Rights::Current] {
            let authority = Withdrawal {
                host: Host::open(),
                right,
                stop,
                revoked: Cell::new(false),
            };
            let denied =
                transact(&mut PgJournal(conn), &authority, request, action)
                    .await;
            ensure!(authority.revoked.get() && denied.is_err());
            ensure!(
                transact(&mut PgJournal(conn), &authority, request, action)
                    .await
                    .is_err()
            );
            ensure!(footprint(conn, request).await? == expected.as_slice());
        }
    }
    Ok(())
}

#[tokio::test]
async fn ten_tenants_revoke_both_rights_at_every_checkpoint() -> Result<()> {
    use Stage::{
        Commit, Input, Intent, Locked, Postings, Proof, Published, Scheduled,
    };
    let (_container, options) = start().await?;
    let mut operator = PgConnection::connect_with(
        &options.clone().username("postgres").password("postgres"),
    )
    .await?;
    support::install(&mut operator).await?;
    let mut conn = connect(&options).await?;
    let host = Host::open();
    let mut history = Vec::new();
    for seed in 0..20 {
        let first = command(seed)?;
        withdraw(
            &mut conn,
            &first,
            Action::Record,
            &[Locked, Input, Scheduled, Commit],
            &[0; 7],
        )
        .await?;
        let recorded =
            submit(&mut conn, &host, &first, Action::Record).await?;
        let candidate = proposal(recorded.recorded_at())?;
        let activate = Action::Activate(&candidate);
        withdraw(
            &mut conn,
            &first,
            activate,
            &[
                Locked, Scheduled, Proof, Postings, Intent, Published, Commit,
            ],
            &[1, 1, 1, 0, 0, 0, 0],
        )
        .await?;
        let active = submit(&mut conn, &host, &first, activate).await?;
        let State::Active(ref receipt) = active else {
            anyhow::bail!("missing publication")
        };
        let mut next = command(seed + 20)?;
        next.scope.domain = first.scope.domain.clone();
        next.request = eskg_core::Key::new("second")
            .map_err(|_| anyhow::anyhow!("invalid key"))?;
        next.expected = receipt.head;
        let pending = submit(&mut conn, &host, &next, Action::Record).await?;
        let newer = proposal(pending.recorded_at())?;
        submit(&mut conn, &host, &next, Action::Activate(&newer)).await?;
        for retry in [Action::Read, Action::Record, activate] {
            withdraw(
                &mut conn,
                &first,
                retry,
                &[Locked, Commit],
                &[1, 2, 0, 2, 4, 2, 2],
            )
            .await?;
            ensure!(submit(&mut conn, &host, &first, retry).await? == active);
        }
        history.push((first, active));
    }
    for (first, original) in history {
        ensure!(footprint(&mut conn, &first).await? == [1, 2, 0, 2, 4, 2, 2]);
        ensure!(
            submit(&mut conn, &host, &first, Action::Read).await? == original
        );
    }
    let result = json!({"control":"rights_withdrawal","tenants":10,"domains_per_tenant":2,"withdrawals":680,"denied_retries":680});
    println!("{result}");
    Ok(())
}

async fn wait_for_blocker(
    observer: &mut PgConnection,
    owner: i32,
    waiter: i32,
) -> sqlx::Result<()> {
    while !sqlx::query_scalar::<_, bool>(
        "SELECT $1::int = ANY(pg_blocking_pids($2))",
    )
    .bind(owner)
    .bind(waiter)
    .fetch_one(&mut *observer)
    .await?
    {
        tokio::task::yield_now().await;
    }
    Ok(())
}

#[tokio::test]
async fn rotation_wins_against_an_already_admitted_activation() -> Result<()> {
    let (_container, options) = start().await?;
    let mut operator = PgConnection::connect_with(
        &options.clone().username("postgres").password("postgres"),
    )
    .await?;
    support::install(&mut operator).await?;
    let mut conn = connect(&options).await?;
    let mut observer = connect(&options).await?;
    let writer: i32 = sqlx::query_scalar("SELECT pg_backend_pid()")
        .fetch_one(&mut conn)
        .await?;
    let owner: i32 = sqlx::query_scalar("SELECT pg_backend_pid()")
        .fetch_one(&mut operator)
        .await?;
    let host = Host::open();
    for tenant in 0..10 {
        let request = command(tenant)?;
        let recorded =
            submit(&mut conn, &host, &request, Action::Record).await?;
        let candidate = proposal(recorded.recorded_at())?;
        let mut tx = operator.begin().await?;
        let rotated = sqlx::query("UPDATE eskg.frontier SET epoch=epoch+1 WHERE tenant=$1 AND domain_key=$2")
            .bind(request.scope.tenant.as_str()).bind(request.scope.domain.as_str()).execute(&mut *tx).await?;
        ensure!(rotated.rows_affected() == 1);
        let release = async {
            wait_for_blocker(&mut observer, owner, writer).await?;
            tx.commit().await
        };
        let activate = Action::Activate(&candidate);
        let (rotation, attempted) = tokio::join!(
            timeout(Duration::from_secs(3), release),
            submit(&mut conn, &host, &request, activate)
        );
        rotation??;
        ensure!(attempted.is_err());
        for retry in [Action::Record, activate, Action::Read] {
            ensure!(submit(&mut conn, &host, &request, retry).await.is_err());
        }
        ensure!(
            footprint(&mut conn, &request).await? == [1, 1, 1, 0, 0, 0, 0]
        );
    }
    let result = json!({"control":"epoch_rotation","tenants":10,"blocked_activations":10});
    println!("{result}");
    Ok(())
}
