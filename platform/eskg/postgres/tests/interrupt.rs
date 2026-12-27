//! Exercise the real adapter with pending work, blocked retries and lost
//! replies.

use std::os::unix::process::ExitStatusExt;
use std::process::Stdio;
use std::time::Duration;

use anyhow::{Context, Result, bail, ensure};
use eskg_postgres::{Action, Command, State};
use eskg_storage_fixture::connect;
use sqlx::postgres::PgConnectOptions;
use sqlx::{Connection, PgConnection};
use tokio::io::{AsyncReadExt, AsyncWriteExt, copy, copy_bidirectional};
use tokio::net::{TcpListener, TcpStream};
use tokio::process::{Child, ChildStdout, Command as Process};
use tokio::time::sleep;

use crate::support::{Host, command, proposal, submit};

pub(super) struct Writer {
    child: Child,
    pipe: ChildStdout,
    gate: Option<(TcpStream, TcpStream)>,
}

impl Writer {
    async fn staged(port: u16, seed: u8) -> Result<Self> {
        let listener = if seed / 10 == 8 {
            Some(TcpListener::bind(("127.0.0.1", 0)).await?)
        } else {
            None
        };
        let destination = match &listener {
            Some(socket) => socket.local_addr()?.port(),
            None => port,
        };
        let mut child = Process::new("platform/eskg/postgres/writer")
            .arg(destination.to_string())
            .arg(seed.to_string())
            .stdout(Stdio::piped())
            .stdin(Stdio::piped())
            .kill_on_drop(true)
            .spawn()?;
        let mut pipe =
            child.stdout.take().context("missing checkpoint pipe")?;
        let gate = if let Some(socket) = listener {
            let (mut client, address) = socket.accept().await?;
            ensure!(address.ip().is_loopback());
            let mut server = TcpStream::connect(("127.0.0.1", port)).await?;
            tokio::select! {
                result=pipe.read_u8()=>ensure!(result?==b'S'),
                result=copy_bidirectional(&mut client,&mut server)=> {
                    result?;
                    bail!("unexpected disconnect")
                },
            }
            Some((client, server))
        } else {
            ensure!(pipe.read_u8().await? == b'S');
            None
        };
        Ok(Self { child, pipe, gate })
    }

    async fn interrupt(
        mut self,
        observer: &mut PgConnection,
        c: &Command,
        pids: [i32; 3],
        cut: u8,
    ) -> Result<()> {
        loop {
            let blocked: i64 = sqlx::query_scalar(
                "SELECT count(*) FROM unnest($1::integer[]) AS pid
                 WHERE cardinality(pg_blocking_pids(pid))>0",
            )
            .bind(pids.to_vec())
            .fetch_one(&mut *observer)
            .await?;
            if blocked == 3 {
                break;
            }
            sleep(Duration::from_millis(2)).await;
        }
        self.allow_commit(observer, c, cut).await?;
        self.terminate().await
    }

    async fn allow_commit(
        &mut self,
        observer: &mut PgConnection,
        c: &Command,
        cut: u8,
    ) -> Result<()> {
        if cut >= 8 {
            self.child
                .stdin
                .as_mut()
                .context("missing control pipe")?
                .write_all(b"C")
                .await?;
            if let Some((client, server)) = self.gate.as_mut() {
                // Commit request goes to PostgreSQL. Withhold all replies.
                tokio::select! {
                    result=observe_commit(observer,c)=>result?,
                    result=copy(client,server)=>{result?;bail!("unexpected disconnect")},
                    result=self.pipe.read_u8()=>{result?;bail!("unexpected acknowledgement")},
                }
            } else {
                ensure!(self.pipe.read_u8().await? == b'A')
            }
        }
        Ok(())
    }

    pub(super) async fn terminate(mut self) -> Result<()> {
        self.child.kill().await?;
        ensure!(self.child.wait().await?.signal() == Some(9));
        Ok(())
    }
}

type Counts = (i64, i64, i64, i64, i64, i64);

fn durable(cut: u8) -> Counts {
    match cut {
        0..=2 => (0, 0, 0, 0, 0, 0),
        3..=7 => (1, 1, 0, 0, 0, 0),
        _ => (1, 0, 1, 2, 1, 1),
    }
}

pub(super) async fn stalled(
    options: &PgConnectOptions,
    observer: &mut PgConnection,
    seed: u8,
) -> Result<Writer> {
    let c = command(seed)?;
    let mut writer = Writer::staged(options.get_port(), seed).await?;
    writer.allow_commit(observer, &c, seed / 10).await?;
    let mut tx = observer.begin().await?;
    check_durable(&mut tx, &c, seed / 10).await?;
    tx.commit().await?;
    Ok(writer)
}

async fn check_durable(
    conn: &mut PgConnection,
    c: &Command,
    cut: u8,
) -> Result<()> {
    ensure!(counts(conn, c).await? == durable(cut));
    let positions: Vec<(i64, i64, bool, bool)> = sqlx::query_as(
        "SELECT position,epoch,known_at IS NOT NULL,
                anchor<>decode(repeat('00',32),'hex') FROM eskg.frontier",
    )
    .fetch_all(conn)
    .await?;
    let expected = match cut {
        0..=2 => None,
        3..=7 => Some((0, 1, false, false)),
        _ => Some((1, 1, true, true)),
    };
    ensure!(positions == expected.as_slice());
    Ok(())
}

pub(super) async fn verify_recovery(
    options: &PgConnectOptions,
    observer: &mut PgConnection,
    seed: u8,
) -> Result<()> {
    let c = command(seed)?;
    let mut tx = observer.begin().await?;
    check_durable(&mut tx, &c, seed / 10).await?;
    tx.commit().await?;
    let (a, b, d) = tokio::try_join!(
        connect(options),
        connect(options),
        connect(options)
    )?;
    let (left, right, ()) =
        tokio::try_join!(reconcile(a, &c), reconcile(b, &c), changed(d, &c))?;
    ensure!(left == right && matches!(left, State::Active(_)));
    let mut after = observer.begin().await?;
    check_durable(&mut after, &c, 9).await?;
    after.commit().await?;
    ensure!(submit(observer, &Host::open(), &c, Action::Read).await? == left);
    Ok(())
}

async fn counts(observer: &mut PgConnection, c: &Command) -> Result<Counts> {
    sqlx::query("SELECT set_config('app.tenant_id',$1,true),set_config('app.eskg_domain',$2,true)")
        .bind(c.scope.tenant.as_str()).bind(c.scope.domain.as_str()).execute(&mut *observer).await?;
    Ok(sqlx::query_as(
        "SELECT (SELECT count(*) FROM eskg.journal),(SELECT count(*) FROM eskg.pending),
           (SELECT count(*) FROM eskg.result),(SELECT count(*) FROM eskg.posting),
           (SELECT count(*) FROM eskg.activation),(SELECT count(*) FROM eskg.outbox)"
    ).fetch_one(observer).await?)
}

async fn observe_commit(
    observer: &mut PgConnection,
    c: &Command,
) -> Result<()> {
    loop {
        let mut tx = observer.begin().await?;
        let complete = counts(&mut tx, c).await? == (1, 0, 1, 2, 1, 1);
        tx.commit().await?;
        if complete {
            return Ok(());
        }
        sleep(Duration::from_millis(2)).await;
    }
}

async fn contender(options: &PgConnectOptions) -> Result<(PgConnection, i32)> {
    let mut conn = connect(options).await?;
    let pid = sqlx::query_scalar("SELECT pg_backend_pid()")
        .fetch_one(&mut conn)
        .await?;
    Ok((conn, pid))
}

async fn reconcile(mut conn: PgConnection, c: &Command) -> Result<State> {
    let host = Host::open();
    let pending = submit(&mut conn, &host, c, Action::Record).await?;
    if matches!(pending, State::Active(_)) {
        return Ok(pending);
    }
    let result = proposal(pending.recorded_at())?;
    submit(&mut conn, &host, c, Action::Activate(&result)).await
}

async fn changed(mut conn: PgConnection, c: &Command) -> Result<()> {
    let mut conflict = c.clone();
    conflict.definition = [77; 32];
    // Use a competing activation so an empty slot can never be claimed by
    // this completion after an interrupted record attempt.
    let bad = proposal(0)?;
    ensure!(
        submit(&mut conn, &Host::open(), &conflict, Action::Activate(&bad))
            .await
            .is_err()
    );
    Ok(())
}

pub(super) async fn exercise(
    options: &PgConnectOptions,
    observer: &mut PgConnection,
    seed: u8,
) -> Result<()> {
    let c = command(seed)?;
    let cut = seed / 10;
    let mut setup = observer.begin().await?;
    ensure!(counts(&mut setup, &c).await? == (0, 0, 0, 0, 0, 0));
    sqlx::query("INSERT INTO eskg.frontier(tenant,domain_key) VALUES($1,$2)")
        .bind(c.scope.tenant.as_str())
        .bind(c.scope.domain.as_str())
        .execute(&mut *setup)
        .await?;
    setup.commit().await?;
    let writer = Writer::staged(options.get_port(), seed).await?;
    let mut reader = connect(options).await?;
    let mut snapshot = reader.begin().await?;
    sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        .execute(&mut *snapshot)
        .await?;
    let initial = if cut < 3 {
        (0, 0, 0, 0, 0, 0)
    } else {
        (1, 1, 0, 0, 0, 0)
    };
    ensure!(counts(&mut snapshot, &c).await? == initial);
    let ((a, p), (b, q), (d, r)) = tokio::try_join!(
        contender(options),
        contender(options),
        contender(options)
    )?;
    let (left, right, (), ()) = tokio::try_join!(
        reconcile(a, &c),
        reconcile(b, &c),
        changed(d, &c),
        writer.interrupt(observer, &c, [p, q, r], cut)
    )?;
    ensure!(left == right && matches!(left, State::Active(_)));
    ensure!(counts(&mut snapshot, &c).await? == initial);
    snapshot.commit().await?;
    let mut after = observer.begin().await?;
    ensure!(counts(&mut after, &c).await? == (1, 0, 1, 2, 1, 1));
    after.commit().await?;
    Ok(())
}
