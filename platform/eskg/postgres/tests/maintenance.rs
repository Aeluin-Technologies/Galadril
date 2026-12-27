//! Real GOL reference closure, trusted fixture inputs and durable replay.

pub mod support;

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use eskg_core::{
    Dependency, DependencyRole, Error, Justification, Key, Kind, Ref,
};
use eskg_gol::maintenance::{Cut, State as Verified};
use eskg_postgres::{
    Action, Authority, Candidate, Canonical, Command, Guard, Maintenance,
    PgJournal, Refused, Rights, Stage, State, transact,
};
use eskg_storage_fixture::{connect, start};
use galadril_ontology::certification::Pin;
use galadril_ontology::rules::{Polarity, Program};

fn fixture() -> Result<(Program, Cut), Error> {
    let program=Program::compile(
        "domain Node = A | B; input Edge(Node, Node); output Reach(Node, Node);
         rule seed: Reach(?x, ?y) :- Edge(?x, ?y);"
    ).map_err(|_|Error::InvalidTuple)?;
    let atom = program
        .atom("Edge", &["A", "B"], Polarity::Support)
        .map_err(|_| Error::InvalidTuple)?;
    let reference =
        |kind, key: &str| Ref::new("tenant0", "owner", kind, key, "one");
    let observation = reference(Kind::Observation, "reading")?;
    let claim = reference(Kind::Assertion, "assertion")?;
    let capture = Justification::new(
        reference(Kind::Evidence, "acquired")?,
        observation.clone(),
        reference(Kind::Activity, "acquisition")?,
        vec![Dependency::new(
            DependencyRole::Source,
            reference(Kind::Source, "source")?,
        )?],
    )?;
    let assertion = Justification::new(
        reference(Kind::Evidence, "derived")?,
        claim.clone(),
        reference(Kind::Activity, "derivation")?,
        vec![Dependency::new(DependencyRole::Observation, observation)?],
    )?;
    Ok((
        program,
        Cut {
            tenant: Key::new("tenant0")?,
            domain: Key::new("domain0")?,
            tenant_pin: [1; 32],
            pin: Pin::new([2; 32], [3; 32], [4; 32])
                .map_err(|_| Error::InvalidKey)?,
            revision: 1,
            claims: BTreeMap::from([(claim, atom)]),
            proofs: vec![capture, assertion],
        },
    ))
}

struct Owner;
impl Authority for Owner {
    type Permit<'a> = Self;

    fn admit(
        &self,
        command: &Command,
        _: Action<'_>,
    ) -> Result<Self, Refused> {
        if command.authority == [1; 32] {
            Ok(Self)
        } else {
            Err(Refused)
        }
    }
}

impl Guard for Owner {
    fn check(
        &self,
        _: Rights,
        _: Stage,
        command: &Command,
        _: Action<'_>,
        _: Option<&State>,
    ) -> bool {
        command.authority == [1; 32]
    }
}

#[tokio::test]
async fn verified_closure_round_trip() -> Result<()> {
    let (program, cut) =
        fixture().map_err(|e| anyhow::anyhow!("GOL fixture: {e:?}"))?;
    let state =
        Verified::rebuild(&program, cut.clone()).map_err(|_| Refused)?;
    let mut command = support::command(0)?;
    command.definition = state.definition();
    command.cut = state.commitment();
    command.payload = Canonical::checked(
        state.manifest().to_vec(),
        Canonical::digest(state.manifest()),
    )?;
    let intent = Canonical::checked(
        b"deliver".to_vec(),
        Canonical::digest(b"deliver"),
    )?;
    let owner = Maintenance::new(&Owner, &state, &intent);
    let (_container, options) = start().await?;
    let mut conn = connect(&options).await?;
    support::install(&mut conn).await?;
    let pending =
        transact(&mut PgJournal(&mut conn), &owner, &command, Action::Record)
            .await?;
    let state =
        Verified::rebuild(&program, cut.clone()).map_err(|_| Refused)?;
    let owner = Maintenance::new(&Owner, &state, &intent);
    let produced_at: i64 = sqlx::query_scalar(
        "SELECT (EXTRACT(EPOCH FROM clock_timestamp())*1000000)::bigint",
    )
    .fetch_one(&mut conn)
    .await?;
    ensure!(produced_at >= pending.recorded_at());
    let result = Candidate::from_maintenance(
        &command,
        &state,
        produced_at,
        intent.clone(),
    )?;
    ensure!(!result.postings.is_empty());
    let mut omitted = result.clone();
    omitted.postings.clear();
    ensure!(
        transact(
            &mut PgJournal(&mut conn),
            &owner,
            &command,
            Action::Activate(&omitted)
        )
        .await
        .is_err()
    );
    let active = transact(
        &mut PgJournal(&mut conn),
        &owner,
        &command,
        Action::Activate(&result),
    )
    .await?;
    let mut fresh = connect(&options).await?;
    ensure!(
        transact(&mut PgJournal(&mut fresh), &owner, &command, Action::Read)
            .await? ==
            active
    );
    let State::Active(receipt) = active else {
        anyhow::bail!("missing active proof")
    };
    let recovered =
        Verified::recover(&program, cut.clone(), receipt.result.proof.bytes())
            .map_err(|_| Refused)?;
    ensure!(recovered.output() == receipt.result.output.bytes());
    ensure!(recovered.postings() == state.postings());
    ensure!(receipt.result.proof.bytes() == state.certificate());
    ensure!(receipt.result.output.bytes() == state.output());
    ensure!(receipt.result.postings.len() == state.postings().len());
    for variant in 0..6 {
        let mut bad = command.clone();
        let other = Key::new("other").map_err(|_| Refused)?;
        match variant {
            0 => bad.scope.tenant = other,
            1 => bad.scope.domain = other,
            2 => bad.expected = receipt.head,
            3 => bad.definition = [7; 32],
            4 => bad.cut = [8; 32],
            _ => bad.payload = intent.clone(),
        }
        ensure!(
            Candidate::from_maintenance(
                &bad,
                &state,
                pending.recorded_at(),
                intent.clone()
            )
            .is_err()
        );
    }
    let mut empty = cut;
    empty.revision = 2;
    empty.claims.clear();
    empty.proofs.clear();
    let delta = recovered
        .advance(&program, empty.clone())
        .map_err(|_| Refused)?;
    ensure!(!delta.removed.is_empty() && delta.next.postings().is_empty());
    let mut next = command.clone();
    next.expected = receipt.head;
    next.request = Key::new("withdraw").map_err(|_| Refused)?;
    next.business = Key::new("withdrawal").map_err(|_| Refused)?;
    next.cut = delta.next.commitment();
    next.payload = Canonical::checked(
        delta.next.manifest().to_vec(),
        Canonical::digest(delta.next.manifest()),
    )?;
    let successor = Maintenance::new(&Owner, &delta.next, &intent);
    let scheduled = transact(
        &mut PgJournal(&mut fresh),
        &successor,
        &next,
        Action::Record,
    )
    .await?;
    let State::Recorded(_) = scheduled else {
        anyhow::bail!("withdrawal must first be durably pending")
    };
    let delta = recovered
        .advance(&program, empty.clone())
        .map_err(|_| Refused)?;
    let successor = Maintenance::new(&Owner, &delta.next, &intent);
    let produced_at: i64 = sqlx::query_scalar(
        "SELECT (EXTRACT(EPOCH FROM clock_timestamp())*1000000)::bigint",
    )
    .fetch_one(&mut fresh)
    .await?;
    let withdrawn = Candidate::from_maintenance(
        &next,
        &delta.next,
        produced_at,
        intent.clone(),
    )?;
    let published = transact(
        &mut PgJournal(&mut fresh),
        &successor,
        &next,
        Action::Activate(&withdrawn),
    )
    .await?;
    let State::Active(ref second) = published else {
        anyhow::bail!("missing withdrawal")
    };
    ensure!(second.result.produced_at == produced_at);
    ensure!(second.result.produced_at >= scheduled.recorded_at());
    ensure!(second.head.position == 2 && second.result.postings.is_empty());
    let replayed =
        Verified::recover(&program, empty, second.result.proof.bytes())
            .map_err(|_| Refused)?;
    let retry = Maintenance::new(&Owner, &replayed, &intent);
    ensure!(
        transact(
            &mut PgJournal(&mut conn),
            &retry,
            &next,
            Action::Activate(&withdrawn)
        )
        .await? ==
            published
    );
    ensure!(
        transact(&mut PgJournal(&mut conn), &owner, &command, Action::Read)
            .await? ==
            State::Active(receipt)
    );
    Ok(())
}
