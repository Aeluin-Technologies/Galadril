//! Exercise the private transactional contract, including negative decisions.

pub mod support;

use anyhow::{Result, ensure};
use eskg_postgres::{Action, Head, State};
use eskg_storage_fixture::{connect, start};
use support::{Host, command, proposal, submit};

#[tokio::test]
async fn atomic_publication_and_retry() -> Result<()> {
    let (_container, options) = start().await?;
    let mut conn = connect(&options).await?;
    support::install(&mut conn).await?;
    let host = Host::open();
    let first = command(0)?;
    sqlx::query("SET default_transaction_isolation = 'repeatable read'")
        .execute(&mut conn)
        .await?;
    ensure!(
        submit(&mut conn, &host, &first, Action::Record)
            .await
            .is_err()
    );
    sqlx::query("SET default_transaction_isolation = 'read committed'")
        .execute(&mut conn)
        .await?;
    let recorded = submit(&mut conn, &host, &first, Action::Record).await?;
    ensure!(matches!(recorded, State::Recorded(_)));
    ensure!(
        submit(&mut conn, &host, &first, Action::Read)
            .await
            .is_err()
    );
    let result = proposal(recorded.recorded_at())?;
    let mut stale = first.clone();
    stale.fence = 2;
    ensure!(
        submit(&mut conn, &host, &stale, Action::Activate(&result))
            .await
            .is_err()
    );
    host.deny_commit.set(true);
    ensure!(
        submit(&mut conn, &host, &first, Action::Activate(&result))
            .await
            .is_err()
    );
    host.deny_commit.set(false);
    ensure!(
        submit(&mut conn, &host, &first, Action::Record).await? == recorded
    );
    let active =
        submit(&mut conn, &host, &first, Action::Activate(&result)).await?;
    let State::Active(ref receipt) = active else {
        anyhow::bail!("missing publication")
    };
    ensure!(
        receipt.head.position == 1 &&
            receipt.known_at >= receipt.proof_recorded_at
    );
    ensure!(
        submit(&mut conn, &host, &first, Action::Activate(&result)).await? ==
            active
    );
    ensure!(submit(&mut conn, &host, &first, Action::Read).await? == active);
    host.deny_current.set(true);
    ensure!(
        submit(&mut conn, &host, &first, Action::Record)
            .await
            .is_err()
    );
    ensure!(
        submit(&mut conn, &host, &first, Action::Read)
            .await
            .is_err()
    );
    host.deny_current.set(false);
    host.deny_old.set(true);
    ensure!(
        submit(&mut conn, &host, &first, Action::Read)
            .await
            .is_err()
    );
    host.deny_old.set(false);
    let mut changed = first.clone();
    changed.definition = [7; 32];
    ensure!(
        submit(&mut conn, &host, &changed, Action::Record)
            .await
            .is_err()
    );
    let mut second = command(10)?;
    second.scope.domain = first.scope.domain.clone();
    ensure!(second.expected == Head::GENESIS);
    ensure!(
        submit(&mut conn, &host, &second, Action::Record)
            .await
            .is_err()
    );
    second.expected = receipt.head;
    second.scope.grant =
        eskg_core::Key::new("other").map_err(|_| anyhow::anyhow!("grant"))?;
    let mut repeated = second.clone();
    repeated.business = first.business.clone();
    ensure!(
        submit(&mut conn, &host, &repeated, Action::Record)
            .await
            .is_err()
    );
    let next = submit(&mut conn, &host, &second, Action::Record).await?;
    let successor = proposal(next.recorded_at())?;
    submit(&mut conn, &host, &second, Action::Activate(&successor)).await?;
    ensure!(submit(&mut conn, &host, &first, Action::Read).await? == active);
    support::corrupt(&mut conn, &first).await?;
    ensure!(
        submit(&mut conn, &host, &first, Action::Read)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn non_owner_custody_and_epoch_rotation() -> Result<()> {
    use sqlx::{Connection, PgConnection};
    let (_container, options) = start().await?;
    let mut conn = connect(&options).await?;
    // The disposable fixture has verified a loopback-only container endpoint.
    let mut operator = PgConnection::connect_with(
        &options.username("postgres").password("postgres"),
    )
    .await?;
    support::install(&mut operator).await?;
    let limited: bool = sqlx::query_scalar(
        "SELECT relowner <> current_user::regrole AND
           NOT has_column_privilege(current_user,'eskg.frontier','epoch','UPDATE')
           AND NOT has_column_privilege(current_user,'eskg.frontier','epoch','INSERT')
           AND NOT has_column_privilege(current_user,'eskg.frontier','position','INSERT')
           AND NOT has_column_privilege(current_user,'eskg.frontier','anchor','INSERT')
           AND NOT has_column_privilege(current_user,'eskg.frontier','known_at','INSERT')
         FROM pg_class WHERE oid='eskg.frontier'::regclass"
    ).fetch_one(&mut conn).await?;
    ensure!(limited);
    let host = Host::open();
    for seed in 0..=4 {
        let first = command(seed)?;
        let recorded =
            submit(&mut conn, &host, &first, Action::Record).await?;
        let original = proposal(recorded.recorded_at())?;
        let active =
            submit(&mut conn, &host, &first, Action::Activate(&original))
                .await?;
        let State::Active(receipt) = active else {
            anyhow::bail!("missing first publication")
        };
        let mut next = command(seed + 10)?;
        next.scope.domain = first.scope.domain.clone();
        next.request = eskg_core::Key::new("next")
            .map_err(|_| anyhow::anyhow!("request"))?;
        next.expected = receipt.head;
        let tenant = first.scope.tenant.as_str();
        let damage = match seed {
            0 | 1 => "DELETE FROM eskg.posting WHERE tenant=$1 AND ordinal=1",
            2 => {
                "UPDATE eskg.journal SET recorded_at=recorded_at+1 WHERE tenant=$1 AND position=2"
            },
            3 => "UPDATE eskg.frontier SET epoch=epoch+1 WHERE tenant=$1",
            _ => {
                "UPDATE eskg.journal SET business_key='swapped' WHERE tenant=$1"
            },
        };
        let pending = matches!(seed, 1..=3);
        if pending {
            submit(&mut conn, &host, &next, Action::Record).await?;
        }
        let changed = sqlx::query(damage)
            .bind(tenant)
            .execute(&mut operator)
            .await?;
        ensure!(changed.rows_affected() == 1);
        ensure!(
            submit(&mut conn, &host, &next, Action::Record)
                .await
                .is_err()
        );
        if pending {
            let at:i64=sqlx::query_scalar("SELECT recorded_at FROM eskg.journal WHERE tenant=$1 AND position=2")
                .bind(tenant).fetch_one(&mut operator).await?;
            let result = proposal(at)?;
            ensure!(
                submit(&mut conn, &host, &next, Action::Activate(&result))
                    .await
                    .is_err()
            );
        }
        if seed == 3 {
            ensure!(
                submit(&mut conn, &host, &first, Action::Read)
                    .await
                    .is_err()
            );
            next.fence = 2;
            ensure!(
                submit(&mut conn, &host, &next, Action::Record)
                    .await
                    .is_err()
            );
        }
        let (position,anchor,outstanding,entries):(i64,Vec<u8>,i64,i64)=sqlx::query_as(
            "SELECT position,anchor,(SELECT count(*) FROM eskg.pending WHERE tenant=$1),
             (SELECT count(*) FROM eskg.journal WHERE tenant=$1)
             FROM eskg.frontier WHERE tenant=$1")
            .bind(tenant).fetch_one(&mut operator).await?;
        ensure!(position == 1 && anchor == receipt.head.digest);
        ensure!(
            outstanding == i64::from(pending) && entries == 1 + outstanding
        );
    }
    Ok(())
}

#[tokio::test]
async fn current_read_requires_the_pinned_activation_and_live_rights()
-> Result<()> {
    let (_container, options) = start().await?;
    let mut conn = connect(&options).await?;
    support::install(&mut conn).await?;
    let host = Host::open();
    let first = command(0)?;
    let recorded = submit(&mut conn, &host, &first, Action::Record).await?;
    let result = proposal(recorded.recorded_at())?;
    let active =
        submit(&mut conn, &host, &first, Action::Activate(&result)).await?;
    let State::Active(ref receipt) = active else {
        anyhow::bail!("missing publication")
    };
    let head = receipt.head;
    let read = Action::ReadCurrent(head);
    ensure!(submit(&mut conn, &host, &first, read).await? == active);
    for deny in [&host.deny_old, &host.deny_current, &host.deny_commit] {
        deny.set(true);
        ensure!(submit(&mut conn, &host, &first, read).await.is_err());
        deny.set(false);
    }
    for wrong in [
        Head::GENESIS,
        Head {
            position: -1,
            ..head
        },
        Head {
            position: 2,
            ..head
        },
        Head {
            digest: [0; 32],
            ..head
        },
        Head {
            digest: [7; 32],
            ..head
        },
    ] {
        ensure!(
            submit(&mut conn, &host, &first, Action::ReadCurrent(wrong))
                .await
                .is_err(),
            "a different publication anchor was accepted"
        );
    }
    sqlx::query("SET default_transaction_isolation = 'repeatable read'")
        .execute(&mut conn)
        .await?;
    ensure!(submit(&mut conn, &host, &first, read).await.is_err());
    ensure!(submit(&mut conn, &host, &first, Action::Read).await? == active);
    sqlx::query("SET default_transaction_isolation = 'read committed'")
        .execute(&mut conn)
        .await?;
    ensure!(submit(&mut conn, &host, &first, read).await? == active);
    support::corrupt(&mut conn, &first).await?;
    ensure!(submit(&mut conn, &host, &first, read).await.is_err());
    Ok(())
}

#[tokio::test]
async fn recorded_successor_blocks_current_but_preserves_history() -> Result<()>
{
    use sqlx::Connection;

    let (_container, options) = start().await?;
    let mut conn = connect(&options).await?;
    support::install(&mut conn).await?;
    let host = Host::open();
    let first = command(0)?;
    let recorded = submit(&mut conn, &host, &first, Action::Record).await?;
    let result = proposal(recorded.recorded_at())?;
    let active =
        submit(&mut conn, &host, &first, Action::Activate(&result)).await?;
    let State::Active(ref receipt) = active else {
        anyhow::bail!("missing publication")
    };
    let read = Action::ReadCurrent(receipt.head);
    // Neither a different tenant nor a different domain can block this head.
    for seed in [1, 10] {
        submit(&mut conn, &host, &command(seed)?, Action::Record).await?;
    }
    ensure!(submit(&mut conn, &host, &first, read).await? == active);

    let mut next = first.clone();
    next.expected = receipt.head;
    next.request =
        eskg_core::Key::new("next").map_err(|_| anyhow::anyhow!("request"))?;
    next.business = next.request.clone();
    let recorded = submit(&mut conn, &host, &next, Action::Record).await?;
    ensure!(submit(&mut conn, &host, &first, Action::Read).await? == active);
    ensure!(
        submit(&mut conn, &host, &first, read).await.is_err(),
        "a recorded successor did not invalidate the current read"
    );
    let result = proposal(recorded.recorded_at())?;
    let latest =
        submit(&mut conn, &host, &next, Action::Activate(&result)).await?;
    let State::Active(ref second) = latest else {
        anyhow::bail!("missing successor")
    };
    let current = Action::ReadCurrent(second.head);
    ensure!(submit(&mut conn, &host, &first, read).await.is_err());
    ensure!(submit(&mut conn, &host, &first, current).await.is_err());
    ensure!(submit(&mut conn, &host, &next, current).await? == latest);

    // Simulate damaged custody in this disposable domain. The later journal
    // entry alone must block the read, even across a gap in positions.
    let mut tx = conn.begin().await?;
    sqlx::query("SELECT set_config('app.tenant_id',$1,true),set_config('app.eskg_domain',$2,true)")
        .bind(first.scope.tenant.as_str())
        .bind(first.scope.domain.as_str())
        .execute(&mut *tx).await?;
    let damage = sqlx::query(
        "INSERT INTO eskg.journal
         SELECT tenant, domain_key, 4, actor, 'unpaired', 'unpaired',
                envelope, digest, recorded_at, recording
         FROM eskg.journal WHERE position=2",
    )
    .execute(&mut *tx)
    .await?;
    ensure!(damage.rows_affected() == 1);
    tx.commit().await?;
    ensure!(submit(&mut conn, &host, &next, Action::Read).await? == latest);
    ensure!(submit(&mut conn, &host, &next, current).await.is_err());

    for seed in [1, 10] {
        let other = command(seed)?;
        let pending = submit(&mut conn, &host, &other, Action::Record).await?;
        let candidate = proposal(pending.recorded_at())?;
        let action = Action::Activate(&candidate);
        ensure!(matches!(
            submit(&mut conn, &host, &other, action).await?,
            State::Active(_)
        ));
    }
    let mut third = command(20)?;
    third.scope.domain = first.scope.domain.clone();
    third.request = third.business.clone();
    third.expected = second.head;
    ensure!(
        submit(&mut conn, &host, &third, Action::Record)
            .await
            .is_err(),
        "recorded a new obligation before an unresolved journal successor"
    );
    ensure!(submit(&mut conn, &host, &next, Action::Read).await? == latest);
    Ok(())
}
