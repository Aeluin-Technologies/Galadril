//! One PostgreSQL transaction covers the entire reviewed migration group.

use anyhow::{Context, Result, ensure};
use sqlx::{Postgres, Transaction};

use super::{ledger, links};
use crate::application::ports::instances::{
    CommitGuard, Conflict, InstanceCommit, InstanceScope,
};

pub(super) async fn apply(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    commands: &[InstanceCommit],
    guard: &dyn CommitGuard,
) -> Result<()> {
    ensure!((1..=64).contains(&commands.len()), Conflict);
    let mut ordered: Vec<_> = commands.iter().collect();
    ordered.sort_unstable_by_key(|cmd| &cmd.instance.instance_id);
    let mut heads = Vec::with_capacity(commands.len());
    let mut inserted = 0usize;
    for command in &ordered {
        ensure!(command.migrate_from.is_some(), Conflict);
        let id = &command.instance.instance_id;
        let fresh = ledger::append(tx, scope, command).await?;
        let prior = ledger::lock_head(tx, id).await?.context(Conflict)?;
        if fresh {
            ledger::advance(tx, scope, command, Some(&prior)).await?;
            inserted += 1;
        }
        let (sqlx::types::Json(previous), _) = prior;
        ensure!(fresh || previous == command.instance, Conflict);
        heads.push(previous);
    }
    if inserted != 0 {
        ensure!(inserted == commands.len(), Conflict);
        // Detach every old edge before checking for inbound references
        // from outside the group. Rebuild only against the final heads.
        for command in &ordered {
            links::detach(tx, &command.instance.instance_id).await?;
        }
        for command in &ordered {
            links::require_unreferenced(tx, &command.instance.instance_id)
                .await?;
        }
        for command in ordered {
            links::attach(tx, scope, command).await?;
        }
    }
    for previous in &heads {
        guard.recheck(Some(previous)).await?;
    }
    Ok(())
}
