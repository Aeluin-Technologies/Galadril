//! Exclusive disk journal. Any uncertain write poisons the process until
//! restart.
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use anyhow::{Context, Result, ensure};
use serde::de::DeserializeOwned;
use tempfile::NamedTempFile;

use crate::application::{Persistence, Revocation};
use crate::domain::{Lease, Ledger, Policy, Termination, Ticket};

/// Cap both operator configuration and persisted recovery images.
pub(crate) fn read<T: DeserializeOwned>(path: &Path) -> Result<T> {
    let mut bytes = Vec::new();
    File::open(path)?
        .take(1024 * 1024 + 1)
        .read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= 1024 * 1024, "Oversized configuration");
    Ok(serde_json::from_slice(&bytes)?)
}

struct State {
    _lock: File,
    directory: PathBuf,
    policy: Policy,
    ledger: Option<Ledger>,
}

impl State {
    /// Synchronize file contents and the directory entry before replying.
    fn persist(&self, ledger: &Ledger) -> Result<()> {
        let mut next = NamedTempFile::new_in(&self.directory)?;
        serde_json::to_writer(&mut next, ledger)?;
        next.as_file().sync_all()?;
        next.persist(self.directory.join("ledger.json"))?;
        File::open(&self.directory)?.sync_all()?;
        Ok(())
    }
}

pub(crate) struct Journal(Arc<Mutex<State>>);

impl Journal {
    /// Recover a single writer without forgetting retired deployments.
    pub fn open(
        directory: &Path,
        policy: Policy,
    ) -> Result<(Self, Vec<Lease>)> {
        policy.validate()?;
        let owner = directory.join("owner");
        let initialized = owner.try_exists()?;
        let lock = File::options()
            .write(true)
            .create_new(!initialized)
            .truncate(false)
            .open(owner)?;
        lock.try_lock()?;
        let path = directory.join("ledger.json");
        ensure!(
            initialized == path.try_exists()?,
            "Incomplete execution journal"
        );
        let ledger: Ledger = if initialized {
            read(&path)?
        } else {
            Ledger::default()
        };
        let pending: Vec<_> = ledger.active.values().cloned().collect();
        ensure!(
            pending.iter().all(|l| policy.slots.contains(&l.slot)),
            "Unresolved retired slot"
        );
        let state = State {
            _lock: lock,
            directory: directory.to_path_buf(),
            policy,
            ledger: Some(ledger),
        };
        if !initialized {
            state
                .persist(state.ledger.as_ref().context("Missing journal")?)?;
        }
        Ok((Self(Arc::new(Mutex::new(state))), pending))
    }

    /// Poison uncertain state and isolate synchronous disk I/O from RPCs.
    async fn change<T: Send + 'static>(
        &self,
        transition: impl FnOnce(&mut Ledger, &Policy) -> Result<T> + Send + 'static,
    ) -> Result<T> {
        let state = Arc::clone(&self.0);
        tokio::task::spawn_blocking(move || {
            let mut state = state
                .lock()
                .map_err(|_| anyhow::anyhow!("Unavailable journal"))?;
            let mut next =
                state.ledger.as_ref().context("Uncertain journal")?.clone();
            let result = transition(&mut next, &state.policy)?;
            state.ledger = None;
            state.persist(&next)?;
            state.ledger = Some(next);
            Ok(result)
        })
        .await?
    }
}

#[async_trait::async_trait]
impl Persistence for Journal {
    /// Make the lease and replay entry durable in one writer transition.
    async fn reserve(&self, ticket: &Ticket, now: u64) -> Result<Lease> {
        let ticket = ticket.clone();
        self.change(move |ledger, policy| ledger.reserve(policy, &ticket, now))
            .await
    }

    /// Persist the running phase before the application can send any bytes.
    async fn begin(
        &self,
        lease: &Lease,
        ticket: &Ticket,
        now: u64,
    ) -> Result<()> {
        let lease = lease.clone();
        let ticket = ticket.clone();
        self.change(move |ledger, _| ledger.begin(&lease, &ticket, now))
            .await
    }

    /// Commit the evidence-bound retirement before acknowledging the release.
    async fn finish(
        &self,
        lease: &Lease,
        evidence: Termination,
    ) -> Result<()> {
        let lease = lease.clone();
        self.change(move |ledger, _| ledger.finish(&lease, evidence))
            .await
    }
}

pub(crate) struct Denials(pub PathBuf, pub Arc<Journal>);

#[async_trait::async_trait]
impl Revocation for Denials {
    /// Persist new denials before assessing the current ticket.
    async fn check(&self, ticket: &Ticket, now: u64) -> Result<()> {
        let path = self.0.clone();
        let state = Arc::clone(&self.1.0);
        let ticket = ticket.clone();
        tokio::task::spawn_blocking(move || {
            let denied: Vec<[u8; 32]> = read(&path)?;
            let mut state = state
                .lock()
                .map_err(|_| anyhow::anyhow!("Unavailable journal"))?;
            let ledger = state.ledger.as_ref().context("Uncertain journal")?;
            if !denied.is_empty() {
                let mut next = ledger.clone();
                if next.deny(&denied) {
                    state.ledger = None;
                    state.persist(&next)?;
                    state.ledger = Some(next);
                }
            }
            state
                .ledger
                .as_ref()
                .context("Uncertain journal")?
                .check_authority(&ticket, now)
        })
        .await?
    }
}

#[cfg(test)]
mod tests;
