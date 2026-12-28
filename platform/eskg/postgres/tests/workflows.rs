//! Persist the same private producer cases across two live PostgreSQL commits.

pub mod support;

use anyhow::{Result, ensure};
use eskg_core::Key;
use eskg_gol::maintenance::State as Verified;
use eskg_postgres::{
    Action, Authority, Candidate, Canonical, Command, Guard, Head,
    Maintenance, PgJournal, Receipt, Refused, Rights, Stage, State, transact,
};
use eskg_producer_histories::{Generation, histories};
use eskg_storage_fixture::{connect, start};
use sqlx::{Connection, PgConnection};

struct Owner<'a> {
    approved: &'a Command,
    denied: Option<Rights>,
}

impl Authority for Owner<'_> {
    type Permit<'a>
        = &'a Self
    where
        Self: 'a;

    fn admit(
        &self,
        command: &Command,
        _: Action<'_>,
    ) -> Result<Self::Permit<'_>, Refused> {
        if std::ptr::eq(self.approved, command) {
            Ok(self)
        } else {
            Err(Refused)
        }
    }
}

impl Guard for &Owner<'_> {
    fn check(
        &self,
        right: Rights,
        _: Stage,
        command: &Command,
        _: Action<'_>,
        _: Option<&State>,
    ) -> bool {
        std::ptr::eq(self.approved, command) && self.denied != Some(right)
    }
}

fn seal(bytes: &[u8]) -> Result<Canonical> {
    Ok(Canonical::checked(
        bytes.to_vec(),
        Canonical::digest(bytes),
    )?)
}

fn request(
    frame: &Generation,
    state: &Verified,
    head: Head,
) -> Result<Command> {
    let mut request = support::command(0)?;
    request.scope.tenant = frame.cut.tenant.clone();
    request.scope.domain = frame.cut.domain.clone();
    request.expected = head;
    request.request = Key::new(&format!("publish-{}", frame.cut.revision))
        .map_err(|_| Refused)?;
    request.business = request.request.clone();
    request.definition = state.definition();
    request.cut = state.commitment();
    request.payload = seal(state.manifest())?;
    Ok(request)
}

struct Saved {
    request: Command,
    receipt: Receipt,
}

fn solve(input: &Generation, prior: Option<&Verified>) -> Result<Verified> {
    let fresh = Verified::rebuild(&input.program, input.cut.clone())
        .map_err(|_| Refused)?;
    let Some(prior) = prior else { return Ok(fresh) };
    let delta = prior
        .advance(&input.program, input.cut.clone())
        .map_err(|_| Refused)?;
    ensure!(
        delta.next.output() == fresh.output() &&
            delta.next.postings() == fresh.postings() &&
            delta.next.certificate() == fresh.certificate() &&
            delta.next.manifest() == fresh.manifest()
    );
    Ok(delta.next)
}

async fn publish(
    connection: &mut PgConnection,
    input: &Generation,
    previous: Option<&Verified>,
    head: Head,
    delivery: &Canonical,
) -> Result<Saved> {
    let preview = solve(input, previous)?;
    let request = request(input, &preview, head)?;
    let owner = Owner {
        approved: &request,
        denied: None,
    };
    let pending = transact(
        &mut PgJournal(connection),
        &Maintenance::new(&owner, &preview, delivery),
        &request,
        Action::Record,
    )
    .await?;
    ensure!(matches!(pending, State::Recorded(_)));
    let computed = solve(input, previous)?;
    let produced_at: i64 = sqlx::query_scalar(
        "SELECT (EXTRACT(EPOCH FROM clock_timestamp())*1000000)::bigint",
    )
    .fetch_one(&mut *connection)
    .await?;
    ensure!(produced_at >= pending.recorded_at());
    let result = Candidate::from_maintenance(
        &request,
        &computed,
        produced_at,
        delivery.clone(),
    )?;
    let authority = Maintenance::new(&owner, &computed, delivery);
    let active = transact(
        &mut PgJournal(connection),
        &authority,
        &request,
        Action::Activate(&result),
    )
    .await?;
    ensure!(
        active ==
            transact(
                &mut PgJournal(connection),
                &authority,
                &request,
                Action::Activate(&result)
            )
            .await?
    );
    let State::Active(receipt) = active else {
        anyhow::bail!("missing producer receipt")
    };
    Ok(Saved { request, receipt })
}

async fn reload(
    connection: &mut PgConnection,
    input: &Generation,
    saved: &Saved,
    delivery: &Canonical,
) -> Result<Verified> {
    let reference = solve(input, None)?;
    let request = &saved.request;
    for denied in [Rights::Historical, Rights::Current] {
        let blocked = Owner {
            approved: request,
            denied: Some(denied),
        };
        ensure!(
            transact(
                &mut PgJournal(connection),
                &Maintenance::new(&blocked, &reference, delivery),
                request,
                Action::Read
            )
            .await
            .is_err()
        );
    }
    let owner = Owner {
        approved: request,
        denied: None,
    };
    let read = transact(
        &mut PgJournal(connection),
        &Maintenance::new(&owner, &reference, delivery),
        request,
        Action::Read,
    )
    .await?;
    let State::Active(receipt) = read else {
        anyhow::bail!("missing historical receipt")
    };
    ensure!(receipt == saved.receipt);
    let recovered = Verified::recover(
        &input.program,
        input.cut.clone(),
        receipt.result.proof.bytes(),
    )
    .map_err(|_| Refused)?;
    ensure!(
        recovered.output() == receipt.result.output.bytes() &&
            recovered.postings() == reference.postings()
    );
    let explanation =
        recovered.explain(&recovered.commitment(), input.goal, 4096);
    if input.present {
        let proof = explanation.map_err(|_| Refused)?;
        ensure!(!proof.rules().is_empty() && input.cut.claims.len() == 2);
        for (reference, atom) in &input.cut.claims {
            ensure!(proof.occurrences(*atom).contains(reference));
            ensure!(proof.evidence().references().contains(reference));
        }
    } else {
        ensure!(matches!(explanation, Err(eskg_core::Error::Unavailable)));
    }
    Ok(recovered)
}

#[tokio::test]
async fn recover_both_cuts_of_every_producer_workflow() -> Result<()> {
    let cases =
        histories().map_err(|e| anyhow::anyhow!("producer history: {e:?}"))?;
    ensure!(cases.len() == 100);
    let (_container, options) = start().await?;
    let mut operator = PgConnection::connect_with(
        &options.clone().username("postgres").password("postgres"),
    )
    .await?;
    support::install(&mut operator).await?;
    drop(operator);
    let delivery = seal(b"private-evaluation-only")?;
    let mut writer = connect(&options).await?;
    let mut saved = Vec::new();
    for [first, next] in &cases {
        let old = publish(&mut writer, first, None, Head::GENESIS, &delivery)
            .await?;
        let previous = reload(&mut writer, first, &old, &delivery).await?;
        let current = publish(
            &mut writer,
            next,
            Some(&previous),
            old.receipt.head,
            &delivery,
        )
        .await?;
        ensure!(
            current.receipt.head.position == 2 &&
                current.receipt.known_at >= old.receipt.known_at
        );
        saved.push([old, current]);
    }
    writer.close().await?;
    let mut reader = connect(&options).await?;
    let mut live = 0;
    for ([first, next], [old, current]) in cases.iter().zip(saved.iter()) {
        let prior = reload(&mut reader, first, old, &delivery).await?;
        let now = reload(&mut reader, next, current, &delivery).await?;
        ensure!(prior.commitment() != now.commitment());
        ensure!(first.present);
        live += usize::from(next.present);
    }
    ensure!(live == 70);
    Ok(())
}
