//! Independent, synthetic admissions. No external publication authority.
use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{
    Dependency, DependencyRole as Role, Error, Justification, Key, Kind, Ref,
};
use galadril_ontology::certification::Pin;
use galadril_ontology::rules::{Polarity, Program};

use super::{Cut, State, Strategy};

const PATH: &str = "
    domain Node = A | B | C;
    input Edge(Node, Node);
    output Reach(Node, Node);
    rule seed: Reach(?x, ?y) :- Edge(?x, ?y);
    rule step: Reach(?x, ?z) :- Reach(?x, ?y), Edge(?y, ?z);
    rule negative: !Reach(?x, ?y) :- !Edge(?x, ?y);";

fn item(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "issuer", kind, key, "1")
}

fn program() -> Result<Program, Error> {
    Program::compile(PATH).map_err(|_| Error::InvalidTuple)
}

fn inputs(
    program: &Program,
    revision: u64,
    rows: &[(&str, &str, &str)],
) -> Result<Cut, Error> {
    let mut claims = BTreeMap::new();
    let mut proofs = Vec::new();
    for &(key, x, y) in rows {
        let observation = item(Kind::Observation, key)?;
        let claim = item(Kind::Assertion, key)?;
        let activity = item(Kind::Activity, key)?;
        let source = item(Kind::Source, key)?;
        proofs.push(Justification::new(
            item(Kind::Evidence, &format!("o{key}"))?,
            observation.clone(),
            activity.clone(),
            vec![Dependency::new(Role::Source, source)?],
        )?);
        proofs.push(Justification::new(
            item(Kind::Evidence, &format!("c{key}"))?,
            claim.clone(),
            activity,
            vec![Dependency::new(Role::Observation, observation)?],
        )?);
        let edge = program
            .atom("Edge", &[x, y], Polarity::Support)
            .map_err(|_| Error::InvalidTuple)?;
        assert!(claims.insert(claim, edge).is_none());
    }
    Ok(Cut {
        tenant: Key::new("tenant")?,
        domain: Key::new("view")?,
        tenant_pin: [1; 32],
        pin: Pin::new([2; 32], [3; 32], [4; 32]).map_err(|_| Error::Scope)?,
        revision,
        claims,
        proofs,
    })
}

#[test]
fn calibration_rejects_excess_proof_units_before_copying_the_cut()
-> Result<(), Error> {
    use super::{Calibration, Order};
    let p = program()?;
    let state = State::rebuild(&p, inputs(&p, 1, &[])?)?;
    let mut next = inputs(&p, 2, &[])?;
    let mut profile = Calibration::new(&state, &next, &Key::new("epoch1")?)?;
    for key in ["1", "2", "3", "4", "5"] {
        next.proofs.push(Justification::new(
            item(Kind::Evidence, key)?,
            item(Kind::Observation, key)?,
            item(Kind::Activity, key)?,
            vec![
                Dependency::new(Role::Source, item(Kind::Source, key)?)?;
                4096
            ],
        )?);
    }
    let environment = Key::new("epoch1")?;
    assert!(matches!(
        Calibration::new(&state, &next, &environment),
        Err(Error::Budget)
    ));
    assert!(matches!(
        profile.measure(&state, &p, &next, Order::ReviseFirst, &environment),
        Err(Error::Budget)
    ));
    Ok(())
}

#[test]
fn measured_component_rebuild_preserves_all_deltas_and_refuses_bad_inputs()
-> Result<(), Error> {
    use std::time::Duration;

    use super::cost::{Calibration, Order};

    let p = program()?;
    let prior = inputs(&p, 1, &[("1", "A", "B"), ("2", "B", "C")])?;
    let state = State::rebuild(&p, prior)?;
    let next = inputs(&p, 2, &[("1", "A", "B"), ("3", "C", "B")])?;
    let expected = state.advance(&p, next.clone())?;
    let environment = Key::new("epoch1")?;
    let mut profile = Calibration::new(&state, &next, &environment)?;
    let fast = Duration::from_micros(1);
    let slow = Duration::from_micros(10);
    for order in [Order::ReviseFirst, Order::RebuildFirst] {
        assert_eq!(
            state
                .adapt(&p, next.clone(), &profile, &environment)?
                .strategy,
            Strategy::Revise
        );
        for _ in 0..3 {
            profile.observe(order, slow, fast)?;
        }
    }
    assert_eq!(
        state
            .adapt(&p, next.clone(), &profile, &Key::new("epoch2")?)?
            .strategy,
        Strategy::Revise,
    );
    let chosen = state.adapt(&p, next.clone(), &profile, &environment)?;
    assert_eq!(chosen.strategy, Strategy::MeasuredRebuild);
    assert_eq!(chosen.next.output(), expected.next.output());
    assert_eq!(chosen.next.certificate(), expected.next.certificate());
    assert_eq!(chosen.next.postings(), expected.next.postings());
    assert_eq!(chosen.invalidated, expected.invalidated);
    assert_eq!(chosen.refreshed, expected.refreshed);
    assert_eq!(chosen.inserted, expected.inserted);
    assert_eq!(chosen.removed, expected.removed);

    let other = inputs(&p, 2, &[])?;
    assert_eq!(
        state.adapt(&p, other, &profile, &environment)?.strategy,
        Strategy::Revise
    );
    let forged = inputs(&p, 2, &[("1", "B", "A"), ("3", "C", "B")])?;
    assert!(state.adapt(&p, forged, &profile, &environment).is_err());
    let mut changed = next.clone();
    changed.pin =
        Pin::new([2; 32], [9; 32], [4; 32]).map_err(|_| Error::Scope)?;
    assert_eq!(
        state.adapt(&p, changed, &profile, &environment)?.strategy,
        Strategy::Rebind
    );
    profile.observe(Order::ReviseFirst, fast, slow)?;
    assert_eq!(
        state.adapt(&p, next, &profile, &environment)?.strategy,
        Strategy::Revise
    );
    Ok(())
}

#[test]
fn trace_keeps_every_grounding_across_cycles_and_coincident_evidence()
-> Result<(), Error> {
    let p = program()?;
    let rows = [
        ("1", "A", "B"),
        ("2", "A", "B"),
        ("3", "B", "A"),
        ("4", "B", "C"),
        ("5", "A", "C"),
        ("6", "C", "C"),
    ];
    let cut = inputs(&p, 1, &rows)?;
    let state = State::rebuild(&p, cut.clone())?;
    let recovered = State::recover(&p, cut, state.certificate())?;
    let goal = p
        .atom("Reach", &["A", "C"], Polarity::Support)
        .map_err(|_| Error::InvalidTuple)?;
    let absent = p
        .atom("Reach", &["A", "C"], Polarity::Refute)
        .map_err(|_| Error::InvalidTuple)?;
    for current in [&state, &recovered] {
        let commitment = current.commitment();
        assert!(matches!(
            current.explain(&commitment, goal, 2),
            Err(Error::Budget)
        ));
        assert!(matches!(
            current.explain(&commitment, absent, 512),
            Err(Error::Unavailable)
        ));
        let why = current.explain(&commitment, goal, 512)?;
        let ab = p
            .atom("Edge", &["A", "B"], Polarity::Support)
            .map_err(|_| Error::InvalidTuple)?;
        assert_eq!(
            why.occurrences(ab),
            &[item(Kind::Assertion, "1")?, item(Kind::Assertion, "2")?]
        );
        assert!(why.occurrences(goal).is_empty());
        assert_eq!(why.evidence().proofs().len(), 12);
        for (key, _, _) in rows {
            assert!(
                why.evidence()
                    .references()
                    .contains(&item(Kind::Source, key)?)
            );
        }
        let model = current.model();
        let mut closure = BTreeSet::from([goal]);
        let mut rules = BTreeSet::new();
        loop {
            let before = closure.len();
            for id in model.supports() {
                let rule =
                    model.snapshot().rules().get(id).ok_or(Error::Conflict)?;
                if closure.contains(&rule.head()) {
                    rules.insert(*id);
                    closure.extend(rule.body());
                }
            }
            if before == closure.len() {
                break;
            }
        }
        assert_eq!(why.rules(), &rules);
        assert_eq!(why.atoms(), &closure);
    }
    let update = state.advance(&p, inputs(&p, 2, &[("5", "A", "C")])?)?;
    assert!(matches!(
        update.next.explain(&state.commitment(), goal, 512),
        Err(Error::Scope)
    ));
    let why = update.next.explain(&update.next.commitment(), goal, 512)?;
    assert_eq!(why.rules().len(), 1);
    assert_eq!(why.evidence().proofs().len(), 2);
    assert!(
        !why.evidence()
            .references()
            .contains(&item(Kind::Source, "1")?)
    );
    Ok(())
}

#[test]
fn loss_of_one_citation_invalidates_descendants_when_membership_is_equal()
-> Result<(), Error> {
    let p = program()?;
    let initial =
        inputs(&p, 1, &[("1", "A", "B"), ("2", "A", "B"), ("3", "B", "C")])?;
    let saved = State::rebuild(&p, initial)?;
    let goal = p
        .atom("Reach", &["A", "C"], Polarity::Support)
        .map_err(|_| Error::InvalidTuple)?;
    let source = item(Kind::Source, "1")?;
    assert!(saved.affected(&source)?.contains(&goal));
    let after = inputs(&p, 2, &[("2", "A", "B"), ("3", "B", "C")])?;
    let update = saved.advance(&p, after.clone())?;
    assert_eq!(update.strategy, Strategy::Revise);
    assert!(update.inserted.is_empty() && update.removed.is_empty());
    assert!(update.invalidated.contains(&goal));
    assert!(update.next.affected(&source)?.is_empty());
    assert!(saved.affected(&source)?.contains(&goal));
    let cold = State::rebuild(&p, after.clone())?;
    assert_eq!(cold.certificate(), update.next.certificate());
    assert_eq!(cold.postings(), update.next.postings());
    let recovered = State::recover(&p, after, cold.certificate())?;
    assert_eq!(cold.output(), recovered.output());
    let swapped = inputs(&p, 2, &[("1", "A", "B"), ("3", "B", "C")])?;
    assert!(State::recover(&p, swapped, cold.certificate()).is_err());
    Ok(())
}

#[test]
fn foreign_discontinuous_and_unsupported_revisions_are_refused()
-> Result<(), Error> {
    let p = program()?;
    let one = inputs(&p, 1, &[("1", "A", "B")])?;
    let old = State::rebuild(&p, one.clone())?;
    assert!(old.advance(&p, one).is_err());
    let mut next = inputs(&p, 2, &[("1", "A", "B")])?;
    next.domain = Key::new("other")?;
    assert!(old.advance(&p, next).is_err());
    let mut forged = inputs(&p, 2, &[("1", "A", "C")])?;
    assert!(old.advance(&p, forged.clone()).is_err());
    forged.proofs.clear();
    assert!(State::rebuild(&p, forged).is_err());
    let mut hypothesis = inputs(&p, 2, &[("2", "A", "C")])?;
    let (_, atom) = hypothesis.claims.pop_first().ok_or(Error::Conflict)?;
    assert!(
        hypothesis
            .claims
            .insert(item(Kind::Hypothesis, "2")?, atom)
            .is_none()
    );
    assert!(old.advance(&p, hypothesis).is_err());
    Ok(())
}

#[test]
fn opaque_selection_change_requires_fresh_obligations() -> Result<(), Error> {
    let program = program()?;
    for rows in [&[("1", "A", "B")][..], &[]] {
        let old = State::rebuild(&program, inputs(&program, 1, rows)?)?;
        let mut modified = inputs(&program, 2, rows)?;
        let same = old.advance(&program, modified.clone())?;
        assert!(!same.obligations_changed);
        assert!(same.invalidated.is_empty() && same.refreshed.is_empty());
        modified.pin =
            Pin::new([2; 32], [3; 32], [5; 32]).map_err(|_| Error::Scope)?;
        let fresh = old.advance(&program, modified)?;
        assert!(fresh.obligations_changed);
        assert_eq!(&fresh.invalidated, old.model().atoms());
        assert_eq!(&fresh.refreshed, fresh.next.model().atoms());
        assert_ne!(same.next.certificate(), fresh.next.certificate());
    }
    Ok(())
}

#[test]
fn changing_archive_does_not_authorize_an_immutable_claim_rewrite()
-> Result<(), Error> {
    let p = program()?;
    let old = State::rebuild(&p, inputs(&p, 1, &[("1", "A", "B")])?)?;
    let mut altered = inputs(&p, 2, &[("1", "B", "A")])?;
    altered.pin =
        Pin::new([2; 32], [6; 32], [4; 32]).map_err(|_| Error::Scope)?;
    assert!(old.advance(&p, altered).is_err());
    Ok(())
}

#[test]
fn old_addresses_cannot_resurface_after_an_empty_cut() -> Result<(), Error> {
    use eskg_core::{Edit, Entry, Extent, Journal};
    let p = program()?;
    let first = inputs(&p, 1, &[("1", "A", "B")])?;
    let mut journal = Journal::new("tenant", "view")?;
    let mut pins = BTreeSet::new();
    for proof in &first.proofs {
        pins.extend([proof.id(), proof.output(), proof.activity()]);
        pins.extend(proof.inputs().iter().map(Dependency::reference));
    }
    let entries = pins
        .into_iter()
        .map(|pin| {
            let edit = Edit::write(None, pin.clone(), Extent::From(0));
            if pin.kind() == Kind::Observation {
                Entry::observed(edit, 1)
            } else {
                Entry::plain(edit)
            }
        })
        .collect::<Result<Vec<_>, _>>()?;
    journal.record(2, entries)?;
    assert!(first.check_history(&journal, 7).is_err());
    journal.publish(1, 3)?;
    first.check_history(&journal, 7)?;
    let old = item(Kind::Assertion, "1")?;
    let retired = Ref::new("tenant", "issuer", Kind::Assertion, "1", "2")?;
    journal.record(4, vec![Entry::plain(Edit::retire(old, retired))?])?;
    journal.publish(2, 5)?;
    let empty = inputs(&p, 2, &[])?;
    empty.check_history(&journal, 7)?;
    let marker = item(Kind::Revision, "next")?;
    journal.record(
        6,
        vec![Entry::plain(Edit::write(None, marker, Extent::Point(7)))?],
    )?;
    journal.publish(3, 7)?;
    let reused = inputs(&p, 3, &[("1", "A", "C")])?;
    assert_eq!(reused.check_history(&journal, 7), Err(Error::Conflict));
    first.check_history(&journal, 7)?;
    Ok(())
}

#[test]
fn replacing_a_recursive_program_retires_the_complete_old_namespace()
-> Result<(), Error> {
    let path = program()?;
    let direct = Program::compile(
        "domain Node = A | B | C;
        input Edge(Node, Node);
        output Reach(Node, Node);
        rule direct: Reach(?x, ?y) :- Edge(?x, ?y);",
    )
    .map_err(|_| Error::InvalidTuple)?;
    let edges = [("1", "A", "B"), ("2", "B", "C")];
    let initial = State::rebuild(&path, inputs(&path, 1, &edges)?)?;
    let goal = |p: &Program| {
        p.atom("Reach", &["A", "C"], Polarity::Support)
            .map_err(|_| Error::InvalidTuple)
    };
    assert!(initial.model().contains(goal(&path)?));
    let cut = inputs(&direct, 2, &edges)?;
    let update = initial.advance(&direct, cut.clone())?;
    let reference = State::rebuild(&direct, cut.clone())?;
    assert_eq!(update.strategy, Strategy::Rebind);
    assert!(update.obligations_changed);
    assert_eq!(&update.removed, initial.model().atoms());
    assert_eq!(update.invalidated, update.removed);
    assert_eq!(&update.inserted, reference.model().atoms());
    assert_eq!(update.refreshed, update.inserted);
    assert!(!update.next.model().contains(goal(&direct)?));
    assert_eq!(update.next.certificate(), reference.certificate());
    assert_eq!(update.next.postings(), reference.postings());
    assert!(State::recover(&direct, cut, initial.certificate()).is_err());
    let mut alternate = inputs(&direct, 3, &edges)?;
    alternate.pin =
        Pin::new([2; 32], [5; 32], [4; 32]).map_err(|_| Error::Scope)?;
    let rebound = update.next.advance(&direct, alternate)?;
    assert_eq!(rebound.strategy, Strategy::Rebind);
    assert_eq!(rebound.invalidated, update.inserted);
    assert_ne!(rebound.next.certificate(), reference.certificate());
    Ok(())
}

fn with_rival(
    p: &Program,
    revision: u64,
    depth: usize,
    role: Role,
) -> Result<Cut, Error> {
    let mut cut = inputs(p, revision, &[("1", "A", "B")])?;
    cut.proofs.pop().ok_or(Error::InvalidLineage)?;
    let observed = item(Kind::Observation, "1")?;
    let mut prior = item(Kind::Hypothesis, "rival")?;
    cut.proofs.push(Justification::new(
        item(Kind::Evidence, "proposal")?,
        prior.clone(),
        item(Kind::Activity, "propose")?,
        vec![Dependency::new(Role::Observation, observed.clone())?],
    )?);
    for step in 0..depth {
        let key = format!("step{step}");
        let report = item(Kind::Assertion, &key)?;
        cut.proofs.push(Justification::new(
            item(Kind::Evidence, &key)?,
            report.clone(),
            item(Kind::Activity, &key)?,
            vec![Dependency::new(Role::Premise, prior)?],
        )?);
        prior = report;
    }
    let mut dependencies = vec![Dependency::new(role, prior)?];
    if role != Role::Premise {
        dependencies.push(Dependency::new(Role::Observation, observed)?);
    }
    cut.proofs.push(Justification::new(
        item(Kind::Evidence, "decision")?,
        item(Kind::Assertion, "1")?,
        item(Kind::Activity, "decide")?,
        dependencies,
    )?);
    Ok(cut)
}

#[test]
fn a_candidate_cannot_become_a_fact_through_intermediate_premises()
-> Result<(), Error> {
    let p = program()?;
    let empty = State::rebuild(&p, inputs(&p, 1, &[])?)?;
    for depth in [0, 1, 8, 64] {
        let cut = with_rival(&p, 2, depth, Role::Premise)?;
        for reverse in [false, true] {
            let mut ordered = cut.clone();
            if reverse {
                ordered.proofs.reverse();
            }
            assert!(matches!(
                State::rebuild(&p, ordered.clone()),
                Err(Error::InvalidLineage)
            ));
            assert!(matches!(
                empty.advance(&p, ordered),
                Err(Error::InvalidLineage)
            ));
        }
    }
    Ok(())
}

#[test]
fn competing_candidates_stay_visible_for_explanation_and_invalidation()
-> Result<(), Error> {
    let p = program()?;
    let goal = p
        .atom("Reach", &["A", "B"], Polarity::Support)
        .map_err(|_| Error::InvalidTuple)?;
    let rival = item(Kind::Hypothesis, "rival")?;
    for role in [Role::Competitor, Role::Contest, Role::Control] {
        for depth in [0, 3] {
            let cut = with_rival(&p, 1, depth, role)?;
            let state = State::rebuild(&p, cut.clone())?;
            let replay = State::recover(&p, cut, state.certificate())?;
            let why = replay.explain(&state.commitment(), goal, 128)?;
            assert!(why.evidence().references().contains(&rival));
            assert!(replay.affected(&rival)?.contains(&goal));
        }
    }
    Ok(())
}

#[test]
fn a_seeded_cycle_cannot_mask_an_alternative_candidate_proof()
-> Result<(), Error> {
    use galadril_ontology::certification;

    use super::frame::Frame;

    let p = program()?;
    let mut cut = inputs(&p, 1, &[("1", "A", "B")])?;
    let claim = item(Kind::Assertion, "1")?;
    cut.proofs.push(Justification::new(
        item(Kind::Evidence, "loop")?,
        claim.clone(),
        item(Kind::Activity, "step")?,
        vec![Dependency::new(Role::Premise, claim)?],
    )?);
    let valid = State::rebuild(&p, cut.clone())?;
    let alternative = with_rival(&p, 1, 3, Role::Premise)?;
    cut.proofs.extend(
        alternative
            .proofs
            .into_iter()
            .filter(|proof| proof.output().kind() != Kind::Observation),
    );
    // Both cuts project the same fact. Reproduce the old certificate for
    // this exact expanded lineage to isolate admission from byte mismatch.
    cut.proofs.sort_unstable_by(|a, b| a.id().cmp(b.id()));
    let frame = Frame::new(&cut, valid.model().scope())?;
    let bytes = certification::encode(frame.pin, valid.model())
        .map_err(|_| Error::InvalidLineage)?;
    certification::verify(frame.pin, valid.model().snapshot(), &bytes)
        .map_err(|_| Error::InvalidLineage)?;
    assert!(matches!(
        State::recover(&p, cut.clone(), &bytes),
        Err(Error::InvalidLineage)
    ));
    assert!(matches!(
        State::rebuild(&p, cut),
        Err(Error::InvalidLineage)
    ));
    Ok(())
}
