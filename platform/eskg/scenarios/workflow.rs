//! Two complete publications with independent historical and current reads.

use eskg_core::{
    Edit, Entry, Error, Extent, Journal, Kind, ObservationTime, Ref,
    TimeFilter,
};
use eskg_gol::Model;

use crate::producers::Session;
use crate::{Change, Result, Shape, graph, item};

fn selection(
    journal: &Journal,
    key: &Ref,
    cut: u64,
    instant: i64,
) -> Result<Option<Ref>> {
    Ok(journal
        .select(key.stable(), cut, TimeFilter::At(instant))?
        .map(|r| r.head().edit().reference().clone()))
}

fn initial(proofs: &[eskg_core::Justification]) -> Result<Journal> {
    let mut journal = Journal::new("tenant", "study")?;
    let mut entries = Vec::new();
    let mut pins = proofs
        .iter()
        .map(|proof| proof.output().clone())
        .collect::<std::collections::BTreeSet<_>>();
    for (number, kind) in [
        (1, Kind::Source),
        (5, Kind::Source),
        (12, Kind::Entity),
        (13, Kind::Entity),
        (20, Kind::Definition),
        (23, Kind::Definition),
    ] {
        pins.insert(item(kind, number, 1)?);
    }
    for pin in pins {
        let kind = pin.kind();
        let extent = if kind == Kind::DerivedKnowledge {
            Extent::Point(7)
        } else {
            Extent::period(0, 10)?
        };
        let edit = Edit::write(None, pin, extent);
        entries.push(if kind == Kind::Observation {
            Entry::observed(edit, 2)?
        } else {
            Entry::plain(edit)?
        });
    }
    let cut = journal.record(10, entries)?;
    assert_eq!(journal.known_by(11), 0);
    journal.publish(cut, 12)?;
    Ok(journal)
}

fn replacement(kind: Kind, n: u32, end: i64, retire: bool) -> Result<Edit> {
    let old = item(kind, n, 1)?;
    let next = item(kind, n, 2)?;
    Ok(if retire {
        Edit::retire(old, next)
    } else {
        Edit::write(Some(old), next, Extent::period(0, end)?)
    })
}

fn update(
    change: Change,
    observed: i64,
    end: i64,
    conclusion: bool,
) -> Result<Vec<Entry>> {
    let withdrawn = change == Change::Withdraw;
    let mut entries =
        vec![Entry::plain(replacement(Kind::Source, 1, 10, withdrawn)?)?];
    let obs = replacement(Kind::Observation, 2, end, withdrawn)?;
    entries.push(if withdrawn {
        Entry::plain(obs)?
    } else {
        Entry::observed(obs, observed)?
    });
    let partial = change == Change::Partial;
    entries.push(Entry::plain(replacement(
        Kind::Assertion,
        3,
        end,
        withdrawn || partial,
    )?)?);
    if partial {
        for (n, from, to) in [(31, 0, 5), (32, 5, 10)] {
            let child = Edit::derive(
                item(Kind::Assertion, n, 1)?,
                Extent::period(from, to)?,
                vec![item(Kind::Assertion, 3, 1)?],
            )?;
            entries.push(Entry::plain(child)?);
        }
    }
    for n in [7, 8] {
        entries.push(Entry::plain(replacement(
            Kind::Hypothesis,
            n,
            10,
            withdrawn,
        )?)?);
    }
    let previous = item(Kind::DerivedKnowledge, 9, 1)?;
    let next = item(Kind::DerivedKnowledge, 9, 2)?;
    entries.push(Entry::plain(if conclusion {
        Edit::write(Some(previous), next, Extent::Point(7))
    } else {
        Edit::retire(previous, next)
    })?);
    if matches!(change, Change::Ontology | Change::Model) {
        if change == Change::Ontology {
            entries.push(Entry::plain(replacement(
                Kind::Source,
                5,
                10,
                false,
            )?)?);
        }
        entries.push(Entry::observed(
            replacement(Kind::Observation, 6, 10, false)?,
            2,
        )?);
        entries.push(Entry::plain(replacement(
            Kind::Assertion,
            4,
            10,
            false,
        )?)?);
    }
    if matches!(change, Change::Model | Change::Rule) {
        let number = if change == Change::Rule { 20 } else { 23 };
        entries.push(Entry::plain(replacement(
            Kind::Definition,
            number,
            10,
            false,
        )?)?);
    }
    Ok(entries)
}

pub(super) fn run(
    change: Change,
    shape: Shape,
    case: usize,
    model: &Model,
    migrated: &Model,
) -> Result<(String, [crate::Generation; 2])> {
    let history = std::cell::RefCell::new(Vec::new());
    let first = Session {
        history: &history,
        model,
        case,
        cut: 1,
        model_version: 1,
        recorded: 10,
        deployment: 1,
        foreign: false,
    };
    let positive_report = first.vision(2, 10, 12, 10, true, false)?;
    let opposing_report = first.contrary(12)?;
    assert_eq!(
        first.linkage("compare", [9999, 2]),
        Err(Error::InvalidTuple)
    );
    let rivals = first.linkage("compare", [5500, 4500])?;
    let (initial_links, mut before) = first.amarth(
        &[positive_report, opposing_report.clone()],
        Some(rivals),
        false,
    )?;
    let initial_links = initial_links.ok_or(Error::InvalidLineage)?;
    if shape == Shape::Roles {
        first.relation()?;
    }
    if shape == Shape::Foreign {
        let foreign = Session {
            foreign: true,
            ..first
        };
        assert_eq!(
            foreign.vision(2, 10, 12, 10, true, false),
            Err(Error::Scope)
        );
    }
    let mut proofs = graph::exercise(shape)?;
    graph::check_premises(&proofs, &initial_links, 1)?;
    before.cut.proofs.clone_from(&proofs);
    let mut journal = initial(&proofs)?;
    let topology = format!("{proofs:?}");
    let previous = item(Kind::DerivedKnowledge, 9, 1)?;
    let src = item(Kind::Source, 1, 1)?;
    let prior = journal.known_by(12);
    assert_eq!(
        selection(&journal, &previous, prior, 7)?,
        Some(previous.clone())
    );
    let deployment = if change == Change::Ontology { 2 } else { 1 };
    let model_version = if change == Change::Model { 2 } else { 1 };
    let (observed, recorded, known) = if change == Change::Late {
        (-40, 80, 100)
    } else {
        (4, 15, 20)
    };
    let migrated_history = std::cell::RefCell::new(Vec::new());
    let next = Session {
        history: if change == Change::Model {
            &migrated_history
        } else {
            &history
        },
        recorded,
        model: if deployment == 2 { migrated } else { model },
        case,
        cut: 2,
        model_version,
        deployment,
        foreign: false,
    };
    let end = if change == Change::Expire { 5 } else { 10 };
    let positive = change != Change::Oppose;
    let (proposal, masses) = match change {
        Change::Merge => ("merge", [8500, 1500]),
        Change::Split => ("split", [3500, 6500]),
        Change::Model => ("compare", [4900, 5100]),
        _ => ("compare", [5500, 4500]),
    };
    let mut reports =
        vec![if matches!(change, Change::Model | Change::Ontology) {
            next.contrary(known)?
        } else {
            opposing_report
        }];
    let mut candidates = None;
    if change != Change::Withdraw {
        reports.push(next.vision(
            observed,
            recorded,
            known,
            end,
            positive,
            change == Change::Partial,
        )?);
        candidates = Some(next.linkage(proposal, masses)?);
    } else {
        next.withdraw()?;
    }
    let expected =
        !matches!(change, Change::Oppose | Change::Withdraw | Change::Expire);
    let (links, mut after) =
        next.amarth(&reports, candidates, change == Change::Rule)?;
    let conflict = links.is_some();
    assert_eq!(conflict, expected);
    let batch = update(change, observed, end, conflict)?;
    let causes = batch
        .iter()
        .map(|entry| entry.reference().clone())
        .collect::<Vec<_>>();
    graph::extend(&mut proofs, change, conflict)?;
    after.cut.proofs.clone_from(&proofs);
    if let Some(premises) = links {
        graph::check_premises(&proofs, &premises, 2)?;
    }
    let index = eskg_core::Provenance::new("tenant", proofs, 1024)?;
    let normalized = format!(
        "{topology}/{batch:?}/{proposal}/{deployment}/{model_version}/{known}/{positive}"
    );
    let current = journal.record(recorded, batch.clone())?;
    assert_eq!(journal.record(recorded, batch), Err(Error::Conflict));
    assert_eq!(journal.recorded_by(recorded), current);
    assert_eq!(journal.known_by(known - 1), prior);
    assert_eq!(
        selection(&journal, &src, current, 7),
        Err(Error::Unavailable)
    );
    journal.publish(current, known)?;
    crate::read::verify(&journal, &index, shape, change, expected, &causes)?;
    for instant in [2, 4, 5, 6, 8] {
        for cut in [prior, current] {
            assert_eq!(selection(&journal, &previous, cut, instant)?, None);
        }
    }
    assert_eq!(journal.known_by(known), current);
    assert_eq!(selection(&journal, &src, prior, 7)?, Some(src.clone()));
    assert_eq!(
        selection(&journal, &src, current, 7)?,
        if change == Change::Withdraw {
            None
        } else {
            Some(item(Kind::Source, 1, 2)?)
        }
    );
    assert_eq!(
        selection(&journal, &previous, prior, 7)?,
        Some(previous.clone())
    );
    assert_eq!(
        selection(&journal, &previous, current, 7)?,
        if expected {
            Some(item(Kind::DerivedKnowledge, 9, 2)?)
        } else {
            None
        }
    );
    for n in [7, 8] {
        assert!(
            selection(&journal, &item(Kind::Entity, n, 1)?, current, 2)?
                .is_none()
        );
        let candidate = item(Kind::Entity, n + 5, 1)?;
        assert_eq!(
            selection(&journal, &candidate, current, 2)?,
            Some(candidate.clone())
        );
        let rival = item(Kind::Hypothesis, n, 1)?;
        assert_eq!(
            selection(&journal, &rival, current, 2)?.is_some(),
            change != Change::Withdraw
        );
    }
    if change == Change::Partial {
        for (n, at, outside) in [(31, 4, 5), (32, 5, 4)] {
            let child = item(Kind::Assertion, n, 1)?;
            assert_eq!(
                selection(&journal, &child, current, at)?,
                Some(child.clone())
            );
            assert_eq!(selection(&journal, &child, current, outside)?, None);
        }
    }
    if change != Change::Withdraw {
        let obs = item(Kind::Observation, 2, 2)?;
        let row = journal
            .select(obs.stable(), current, TimeFilter::At(2))?
            .ok_or(Error::Unavailable)?;
        assert_eq!(row.observed_at(), ObservationTime::At(observed));
        assert_eq!(row.recorded_at(), recorded);
        assert_eq!(row.known_at(), known);
        assert_eq!(selection(&journal, &obs, current, end)?, None);
    }
    Ok((normalized, [before, after]))
}

#[test]
fn opposing_capture_denial_blocks_an_empty_answer() -> Result<()> {
    let shape = Shape::Chain;
    let mut proofs = graph::exercise(shape)?;
    let mut journal = initial(&proofs)?;
    let batch = update(Change::Oppose, 4, 10, false)?;
    let causes = batch
        .iter()
        .map(|entry| entry.reference().clone())
        .collect::<Vec<_>>();
    graph::extend(&mut proofs, Change::Oppose, false)?;
    let index = eskg_core::Provenance::new("tenant", proofs, 1024)?;
    let cut = journal.record(15, batch)?;
    journal.publish(cut, 20)?;
    crate::read::verify(
        &journal,
        &index,
        shape,
        Change::Oppose,
        false,
        &causes,
    )
}
