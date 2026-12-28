//! Public study, simulated correction, real journal and controlled host
//! rights.

pub mod support;

use std::cell::Cell;
use std::time::Instant;

use anyhow::{Result, ensure};
use eskg_core::Key;
use eskg_postgres::*;
use eskg_science::{Dossier, Verified};
use eskg_storage_fixture::{connect, start};

struct Host {
    deny: Cell<Option<Rights>>,
}

impl Authority for Host {
    type Permit<'a> = &'a Self;

    fn admit(
        &self,
        command: &Command,
        _: Action<'_>,
    ) -> Result<Self::Permit<'_>, Refused> {
        (command.authority == [1; 32] && command.fence == 1)
            .then_some(self)
            .ok_or(Refused)
    }
}

impl Guard for &Host {
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        _: &Command,
        _: Action<'_>,
        _: Option<&State>,
    ) -> bool {
        stage != Stage::Commit || self.deny.get() != Some(rights)
    }
}

fn key(name: &str) -> Result<Key> {
    Key::new(name).map_err(|_| anyhow::anyhow!("invalid test key"))
}

fn command(study: &Dossier, head: Head) -> Result<Command> {
    let mut op = support::command(0)?;
    op.scope.purpose = key("audit")?;
    op.scope.destination = key("laboratory")?;
    op.scope.operation = key("study.estimate.v1")?;
    op.request = key(study.run())?;
    op.business = op.request.clone();
    op.expected = head;
    op.cut = study.cut();
    op.payload = study.manifest().clone();
    Ok(op)
}

#[tokio::test]
async fn publication_survives_retry_and_preserves_history() -> Result<()> {
    let start_provider = Instant::now();
    let replay =
        tokio::process::Command::new("platform/amarth/tests/replay_trial")
            .kill_on_drop(true)
            .output()
            .await?;
    let provider = start_provider.elapsed();
    ensure!(replay.status.success() && replay.stdout.len() <= 32768);
    let review = Instant::now();
    let (old, new) = paired_fixture::verified_replays(&replay.stdout)
        .map_err(|_| Refused)?;
    let approval = review.elapsed();
    let changed = replay.stdout.strip_suffix(b"\n").ok_or(Refused)?;
    let mut invalid = changed.to_vec();
    invalid.extend_from_slice(b" \n");
    ensure!(paired_fixture::verified_replays(&invalid).is_err());
    let first = command(&old, Head::GENESIS)?;
    let host = Host {
        deny: Cell::new(None),
    };
    let approved = Verified::new(&host, &old);
    let (_db, options) = start().await?;
    let mut conn = connect(&options).await?;
    support::install(&mut conn).await?;
    let mut journal = PgJournal(&mut conn);
    let record = Instant::now();
    let pending =
        transact(&mut journal, &approved, &first, Action::Record).await?;
    let recorded = record.elapsed();
    let result = old.candidate(pending.recorded_at());
    ensure!(result.postings.len() >= 72);
    let mut incomplete = result.clone();
    incomplete.postings.pop();
    ensure!(
        transact(
            &mut journal,
            &approved,
            &first,
            Action::Activate(&incomplete)
        )
        .await
        .is_err()
    );
    let mut altered = result.clone();
    altered.output = new.candidate(pending.recorded_at()).output;
    ensure!(
        transact(&mut journal, &approved, &first, Action::Activate(&altered))
            .await
            .is_err()
    );
    let publish = Action::Activate(&result);
    host.deny.set(Some(Rights::Current));
    ensure!(
        transact(&mut journal, &approved, &first, publish)
            .await
            .is_err()
    );
    host.deny.set(None);
    ensure!(
        transact(&mut journal, &approved, &first, Action::Record).await? ==
            pending
    );
    let activate = Instant::now();
    let State::Active(original) =
        transact(&mut journal, &approved, &first, publish).await?
    else {
        anyhow::bail!("missing original")
    };
    let activated = activate.elapsed();
    let prior = Action::ReadCurrent(original.head);
    ensure!(
        transact(&mut journal, &approved, &first, prior).await? ==
            State::Active(original.clone())
    );
    let second = command(&new, original.head)?;
    let next = Verified::new(&host, &new);
    ensure!(
        transact(&mut journal, &next, &first, Action::Read)
            .await
            .is_err()
    );
    let at = transact(&mut journal, &next, &second, Action::Record)
        .await?
        .recorded_at();
    // The correction exists even though its replacement estimate does not.
    // A caller asking for the current result must wait or abstain.
    ensure!(
        transact(&mut journal, &approved, &first, prior)
            .await
            .is_err()
    );
    ensure!(
        transact(&mut journal, &approved, &first, Action::Read).await? ==
            State::Active(original.clone())
    );
    let revision = new.candidate(at);
    ensure!(
        revision.output != original.result.output &&
            revision.proof != original.result.proof
    );
    let State::Active(current) =
        transact(&mut journal, &next, &second, Action::Activate(&revision))
            .await?
    else {
        anyhow::bail!("missing correction")
    };
    ensure!(
        original.head.position == 1 &&
            current.head.position == 2 &&
            original.known_at <= current.known_at
    );
    drop(conn);
    let mut reopened = connect(&options).await?;
    let mut journal = PgJournal(&mut reopened);
    let latest = Action::ReadCurrent(current.head);
    ensure!(
        transact(&mut journal, &approved, &first, prior)
            .await
            .is_err()
    );
    ensure!(
        transact(&mut journal, &next, &second, latest).await? ==
            State::Active(current.clone())
    );
    let read = Instant::now();
    ensure!(
        transact(&mut journal, &next, &second, Action::Read).await? ==
            State::Active(current)
    );
    ensure!(
        transact(&mut journal, &approved, &first, publish).await? ==
            State::Active(original)
    );
    println!(
        "TRIAL_NS provider_pair_with_startup={} gol_pair_with_layout={} first_record={} first_activation={} current_and_historical_read={}",
        provider.as_nanos(),
        approval.as_nanos(),
        recorded.as_nanos(),
        activated.as_nanos(),
        read.elapsed().as_nanos()
    );
    for denied in [Rights::Historical, Rights::Current] {
        host.deny.set(Some(denied));
        ensure!(
            transact(&mut journal, &next, &second, latest)
                .await
                .is_err()
        );
        ensure!(
            transact(&mut journal, &approved, &first, Action::Read)
                .await
                .is_err()
        );
    }
    Ok(())
}

#[test]
fn mismatched_scope_or_input_is_refused_before_lookup() -> Result<()> {
    let (old, new) = paired_fixture::revisions().map_err(|_| Refused)?;
    let first = command(&old, Head::GENESIS)?;
    let host = Host {
        deny: Cell::new(None),
    };
    let approved = Verified::new(&host, &old);
    for field in 0..7 {
        let mut changed = first.clone();
        match field {
            0 => changed.scope.tenant = key("tenant1")?,
            1 => changed.scope.destination = key("public")?,
            2 => changed.scope.purpose = key("different")?,
            3 => changed.scope.operation = key("assert")?,
            4 => changed.cut = new.cut(),
            5 => changed.payload = new.manifest().clone(),
            _ => changed.business = key(new.run())?,
        }
        ensure!(approved.admit(&changed, Action::Record).is_err());
    }
    Ok(())
}
