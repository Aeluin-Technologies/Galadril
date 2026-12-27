//! Test-only producer and live authority doubles for private synthetic bytes.

use std::cell::Cell;
use std::io::{self, Read, Write};

use anyhow::{Result, ensure};
use eskg_core::Key;
use eskg_postgres::*;
use sqlx::PgConnection;

/// Pause the child until the supervisor permits the next stage.
///
/// # Errors
/// Fails on an invalid reply or a disconnected control pipe.
pub fn checkpoint(marker: u8) -> Result<()> {
    let mut pipe = io::stdout().lock();
    pipe.write_all(&[marker])?;
    pipe.flush()?;
    let mut command = [0];
    io::stdin().read_exact(&mut command)?;
    ensure!(command == *b"C");
    Ok(())
}

pub struct Host {
    pub deny_old: Cell<bool>,
    pub deny_current: Cell<bool>,
    pub deny_commit: Cell<bool>,
    stop: Option<u8>,
}

impl Host {
    pub fn open() -> Self {
        Self {
            deny_old: Cell::new(false),
            deny_current: Cell::new(false),
            deny_commit: Cell::new(false),
            stop: None,
        }
    }

    pub fn child(stop: u8) -> Self {
        Self {
            stop: Some(stop),
            ..Self::open()
        }
    }
}

impl Authority for Host {
    type Permit<'a> = &'a Host;

    fn admit(
        &self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<Self::Permit<'_>, Refused> {
        if self.deny_current.get() || command.payload.bytes() != b"approved" {
            return Err(Refused);
        }
        if let Action::Activate(result) = action &&
            result.output.bytes() != b"result"
        {
            return Err(Refused);
        }
        Ok(self)
    }
}

impl Guard for &Host {
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        _: &Command,
        action: Action<'_>,
        observed: Option<&State>,
    ) -> bool {
        if rights == Rights::Historical {
            return !self.deny_old.get();
        }
        if self.deny_current.get() ||
            (stage == Stage::Commit && self.deny_commit.get())
        {
            return false;
        }
        if let Some(State::Active(receipt)) = observed &&
            !proposal(receipt.recorded_at)
                .is_ok_and(|result| result == receipt.result)
        {
            return false;
        }
        let halt =
            match (action, stage) {
                (Action::Record, Stage::Locked) => 0,
                (Action::Record, Stage::Input) => 1,
                (Action::Record, Stage::Scheduled) => 2,
                (Action::Activate(_), Stage::Locked) => 3,
                (Action::Activate(_), Stage::Proof) => 4,
                (Action::Activate(_), Stage::Postings) => 5,
                (Action::Activate(_), Stage::Intent) => 6,
                (Action::Activate(_), Stage::Published) => 7,
                (Action::Activate(_), Stage::Commit) => {
                    if self.stop == Some(9) { 9 } else { 8 }
                },
                _ => return true,
            };
        self.stop != Some(halt) || checkpoint(b'S').is_ok()
    }
}

fn key(raw: &str) -> Result<Key> {
    Key::new(raw).map_err(|_| anyhow::anyhow!("invalid test key"))
}

fn blob(raw: &[u8]) -> Result<Canonical> {
    Ok(Canonical::checked(raw.to_vec(), Canonical::digest(raw))?)
}

/// Build one tenant and domain fixture.
///
/// # Errors
/// Propagates rejected keys or canonical bytes.
pub fn command(seed: u8) -> Result<Command> {
    Ok(Command {
        scope: Scope {
            tenant: key(&format!("tenant{}", seed % 10))?,
            domain: key(&format!("domain{}", seed / 10))?,
            principal: key("reader")?,
            workload: key("worker")?,
            grant: key("delegated")?,
            owner: key("owner")?,
            installation: key("installation")?,
            workspace: key("workspace")?,
            collection: key("collection")?,
            purpose: key("test")?,
            destination: key("private")?,
            operation: key("assert")?,
        },
        request: key("opaque")?,
        business: key(&format!("business-{seed}"))?,
        expected: Head::GENESIS,
        fence: 1,
        authority: [1; 32],
        definition: [2; 32],
        cut: [3; 32],
        payload: blob(b"approved")?,
    })
}

/// Produce the expected duplicate posting fixture.
///
/// # Errors
/// Propagates malformed canonical material.
pub fn proposal(produced_at: i64) -> Result<Candidate> {
    Ok(Candidate {
        produced_at,
        output: blob(b"result")?,
        proof: blob(b"manifest")?,
        delivery: blob(b"intent")?,
        postings: vec![
            Posting {
                input: [4; 32],
                consumer: [5; 32]
            };
            2
        ],
    })
}

/// Run a single admitted private operation.
///
/// # Errors
/// Propagates authority, data or transaction failures.
pub async fn submit(
    conn: &mut PgConnection,
    host: &Host,
    command: &Command,
    action: Action<'_>,
) -> Result<State> {
    Ok(transact(&mut PgJournal(conn), host, command, action).await?)
}

/// Provision the dedicated disposable schema.
///
/// # Errors
/// Propagates PostgreSQL setup failures.
pub async fn install(conn: &mut PgConnection) -> Result<()> {
    sqlx::raw_sql(include_str!("../schema.sql"))
        .execute(conn)
        .await?;
    Ok(())
}

/// Remove a posting in the disposable database to exercise refusal.
///
/// # Errors
/// Fails on SQL errors or an unexpected prior fixture.
pub async fn corrupt(conn: &mut PgConnection, c: &Command) -> Result<()> {
    use sqlx::Connection;
    let mut tx = conn.begin().await?;
    sqlx::query("SELECT set_config('app.tenant_id',$1,true),set_config('app.eskg_domain',$2,true)")
        .bind(c.scope.tenant.as_str()).bind(c.scope.domain.as_str()).execute(&mut *tx).await?;
    let damaged =
        sqlx::query("DELETE FROM eskg.posting WHERE position=1 AND ordinal=1")
            .execute(&mut *tx)
            .await?;
    ensure!(damaged.rows_affected() == 1);
    tx.commit().await?;
    Ok(())
}
