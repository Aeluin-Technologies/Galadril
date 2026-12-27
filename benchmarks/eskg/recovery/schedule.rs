//! Coordinate actual blocked database sessions, a snapshot reader and child
//! death.

use std::os::unix::process::ExitStatusExt;
use std::process::Stdio;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail, ensure};
use eskg_storage_fixture::{connect, tenant};
use sqlx::PgConnection;
use sqlx::postgres::PgConnectOptions;
use tokio::io::{AsyncReadExt, AsyncWriteExt, copy, copy_bidirectional};
use tokio::net::{TcpListener, TcpStream};
use tokio::process::{Child, ChildStdout, Command};
use tokio::time::sleep;

use crate::effect::{Case, Cut};
use crate::oracle;

pub(super) struct Outcome {
    pub(super) waiters: i64,
    pub(super) signal: i32,
    pub(super) applied: usize,
    pub(super) recovery_ns: u128,
}

async fn claim(observer: &mut PgConnection, case: Case) -> Result<()> {
    let mut tx = tenant(observer, &case.tenant()).await?;
    sqlx::query(
        "INSERT INTO pipeline_executions
          (idempotency_key,command_id,correlation_id,tenant_id,pipeline,step,status,attempt,
           lease_expires_at,publication_revision,lease_token,sink_admission_sha256)
         VALUES ($1,'probe','local',$2,'fixture','effect','running',1,
          now()+INTERVAL '2 minutes','r1','00000000-0000-0000-0000-000000000001',
          sha256(convert_to($3,'UTF8')))"
    ).bind(case.key()).bind(case.tenant()).bind(case.admission()).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(())
}

async fn contender(options: &PgConnectOptions) -> Result<(PgConnection, i32)> {
    let mut conn = connect(options).await?;
    let pid = sqlx::query_scalar("SELECT pg_backend_pid()")
        .fetch_one(&mut conn)
        .await?;
    Ok((conn, pid))
}

async fn retry(mut conn: PgConnection, case: Case) -> Result<usize> {
    let mut tx = tenant(&mut conn, &case.tenant()).await?;
    case.lock(&mut tx).await?;
    let done = oracle::committed(&mut tx, case).await?;
    oracle::inspect(&mut tx, case, done).await?;
    if !done {
        case.stage(&mut tx, None).await?;
    }
    tx.commit().await?;
    Ok(usize::from(!done))
}

async fn conflict(mut conn: PgConnection, case: Case) -> Result<()> {
    let mut tx = tenant(&mut conn, &case.tenant()).await?;
    ensure!(!case.mark(&mut tx, "changed").await?);
    tx.rollback().await?;
    Ok(())
}

async fn checkpoint(pipe: &mut ChildStdout, marker: u8) -> Result<()> {
    ensure!(pipe.read_u8().await? == marker, "unexpected child response");
    Ok(())
}

struct Writer {
    child: Child,
    pipe: ChildStdout,
    gate: Option<(TcpStream, TcpStream)>,
}

impl Writer {
    async fn staged(port: u16, case: Case) -> Result<Self> {
        let listener = if case.cut() == Cut::ReplyWithheld {
            Some(TcpListener::bind(("127.0.0.1", 0)).await?)
        } else {
            None
        };
        let destination = match &listener {
            Some(socket) => socket.local_addr()?.port(),
            None => port,
        };
        let mut child = Command::new("benchmarks/eskg/recovery/writer")
            .arg(destination.to_string())
            .arg(case.seed.to_string())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .kill_on_drop(true)
            .spawn()?;
        let mut pipe = child.stdout.take().context("missing child pipe")?;
        let gate = if let Some(socket) = listener {
            let (mut client, address) = socket.accept().await?;
            ensure!(address.ip().is_loopback());
            let mut server = TcpStream::connect(("127.0.0.1", port)).await?;
            tokio::select! {
                result=checkpoint(&mut pipe,b'S') => result?,
                result=copy_bidirectional(&mut client,&mut server) => {
                    result?;
                    bail!("early fixture disconnect")
                },
            }
            Some((client, server))
        } else {
            checkpoint(&mut pipe, b'S').await?;
            None
        };
        Ok(Self { child, pipe, gate })
    }

    async fn interrupt(
        mut self,
        observer: &mut PgConnection,
        case: Case,
        pids: [i32; 3],
    ) -> Result<(i64, i32, Instant)> {
        let waiters = loop {
            let blocked: i64 = sqlx::query_scalar(
                "SELECT count(*) FROM unnest($1::integer[]) AS pid
                 WHERE cardinality(pg_blocking_pids(pid))>0",
            )
            .bind(pids.to_vec())
            .fetch_one(&mut *observer)
            .await?;
            if blocked == 3 {
                break blocked;
            }
            sleep(Duration::from_millis(2)).await;
        };
        if case.commits() {
            self.child
                .stdin
                .as_mut()
                .context("child input missing")?
                .write_all(b"C")
                .await?;
            if let Some((client, server)) = self.gate.as_mut() {
                // Forward only the request. No server reply can reach the
                // writer.
                tokio::select! {
                    result = observe_commit(observer,case) => result?,
                    result = copy(client,server) => {
                        result?;
                        bail!("client disconnected before commit observation")
                    },
                    result = self.pipe.read_u8() => {
                        result?;
                        bail!("writer received withheld reply")
                    },
                }
            } else {
                checkpoint(&mut self.pipe, b'A').await?;
            }
        }
        let instant = Instant::now();
        self.child.kill().await?;
        let signal = self
            .child
            .wait()
            .await?
            .signal()
            .context("child exited voluntarily")?;
        ensure!(signal == 9);
        Ok((waiters, signal, instant))
    }
}

async fn observe_commit(
    observer: &mut PgConnection,
    case: Case,
) -> Result<()> {
    loop {
        let mut tx = tenant(observer, &case.tenant()).await?;
        if oracle::committed(&mut tx, case).await? {
            oracle::inspect(&mut tx, case, true).await?;
            tx.commit().await?;
            return Ok(());
        }
        tx.commit().await?;
        sleep(Duration::from_millis(2)).await;
    }
}

pub(super) async fn exercise(
    options: &PgConnectOptions,
    observer: &mut PgConnection,
    case: Case,
) -> Result<Outcome> {
    claim(observer, case).await?;
    let mut reader = connect(options).await?;
    sqlx::query("SET default_transaction_isolation='repeatable read'")
        .execute(&mut reader)
        .await?;
    let mut snapshot = tenant(&mut reader, &case.tenant()).await?;
    oracle::inspect(&mut snapshot, case, false).await?;
    let writer = Writer::staged(options.get_port(), case).await?;
    let mut peer = tenant(observer, &case.tenant()).await?;
    oracle::inspect(&mut peer, case, false).await?;
    peer.commit().await?;

    let ((a, p), (b, q), (c, r)) = tokio::try_join!(
        contender(options),
        contender(options),
        contender(options)
    )?;
    let (left, right, (), (waiters, signal, start)) = tokio::try_join!(
        retry(a, case),
        retry(b, case),
        conflict(c, case),
        writer.interrupt(observer, case, [p, q, r])
    )?;
    oracle::inspect(&mut snapshot, case, false).await?;
    snapshot.commit().await?;
    let mut fresh = tenant(&mut reader, &case.tenant()).await?;
    oracle::inspect(&mut fresh, case, true).await?;
    fresh.commit().await?;
    Ok(Outcome {
        waiters,
        signal,
        applied: left + right,
        recovery_ns: start.elapsed().as_nanos(),
    })
}
