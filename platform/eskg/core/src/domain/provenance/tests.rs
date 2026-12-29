use std::collections::BTreeSet;

use super::*;
use crate::{Error, Kind, Ref};

fn pin(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("t", "issuer", kind, key, "v1")
}

fn proof(
    key: &str,
    output: &Ref,
    roles: &[(DependencyRole, &Ref)],
) -> Result<Justification, Error> {
    let inputs = roles
        .iter()
        .map(|(role, r)| Dependency::new(*role, (*r).clone()))
        .collect::<Result<Vec<_>, _>>()?;
    Justification::new(
        pin(Kind::Evidence, key)?,
        output.clone(),
        pin(Kind::Activity, key)?,
        inputs,
    )
}

#[test]
fn alternatives_retain_all_controls_and_repeated_occurrences()
-> Result<(), Error> {
    use DependencyRole as D;
    let source = pin(Kind::Source, "source")?;
    let observation = pin(Kind::Observation, "reading")?;
    let assertion = pin(Kind::Assertion, "report")?;
    let root = pin(Kind::DerivedKnowledge, "answer")?;
    let rule = pin(Kind::Definition, "rule")?;
    let model = pin(Kind::Definition, "model")?;
    let selection = pin(Kind::Selector, "closed read")?;
    let control = pin(Kind::Decision, "decision")?;
    let competitor = pin(Kind::Hypothesis, "rival")?;
    let rows = vec![
        proof("a", &observation, &[(D::Source, &source)])?,
        proof("b", &assertion, &[(D::Observation, &observation)])?,
        proof("c", &competitor, &[(D::Observation, &observation)])?,
        proof(
            "d",
            &root,
            &[
                (D::Rule, &rule),
                (D::Premise, &assertion),
                (D::Premise, &assertion),
                (D::NegativeRead, &selection),
            ],
        )?,
        proof(
            "e",
            &root,
            &[
                (D::Model, &model),
                (D::Premise, &assertion),
                (D::Competitor, &competitor),
                (D::Control, &control),
            ],
        )?,
    ];
    let graph = Provenance::new("t", rows, 128)?;
    let slice = graph.witness(&root, 128)?;
    let union = graph.witnesses([&root, &assertion, &root], 128)?;
    assert_eq!(slice.references(), union.references());
    assert_eq!(union.proofs().len(), 5);
    assert!(matches!(
        graph.witnesses([&root, &assertion], 2),
        Err(Error::Budget)
    ));
    assert!(matches!(
        graph.witnesses([&root, &source], 128),
        Err(Error::Unavailable)
    ));
    assert_eq!(slice.proofs().len(), 5);
    assert!(slice.proofs().iter().any(|proof| {
        proof
            .inputs()
            .iter()
            .filter(|input| {
                input.role() == D::Premise && input.reference() == &assertion
            })
            .count() ==
            2
    }));
    for r in [
        &source,
        &observation,
        &assertion,
        &rule,
        &model,
        &selection,
        &competitor,
        &control,
        &pin(Kind::Activity, "d")?,
        &pin(Kind::Evidence, "e")?,
    ] {
        assert!(slice.references().contains(r));
        assert!(graph.affected(r, 128)?.contains(&root));
    }
    assert!(matches!(graph.witness(&root, 1), Err(Error::Budget)));
    let mut visits = 0;
    let cancelled = graph.visit_witness(&root, || {
        visits += 1;
        if visits == 4 {
            Err(Error::Cancelled)
        } else {
            Ok(())
        }
    });
    assert!(matches!(cancelled, Err(Error::Cancelled)));
    assert_eq!(visits, 4);
    assert_eq!(graph.affected(&source, 1), Err(Error::Budget));
    assert_eq!(graph.affected_line(source.stable(), 1), Err(Error::Budget));
    Ok(())
}

#[test]
fn only_external_support_grounds_a_cycle() -> Result<(), Error> {
    use DependencyRole as D;
    let source = pin(Kind::Source, "s")?;
    let observation = pin(Kind::Observation, "o")?;
    let rule = pin(Kind::Definition, "r")?;
    let p = pin(Kind::DerivedKnowledge, "p")?;
    let q = pin(Kind::DerivedKnowledge, "q")?;
    let mut rows = vec![
        proof(
            "p",
            &p,
            &[(D::Premise, &q), (D::Rule, &rule), (D::Control, &source)],
        )?,
        proof(
            "q",
            &q,
            &[
                (D::Premise, &p),
                (D::Rule, &rule),
                (D::Observation, &observation),
            ],
        )?,
        proof("o", &observation, &[(D::Source, &source)])?,
    ];
    assert!(matches!(
        Provenance::new("t", rows.clone(), 128),
        Err(Error::InvalidLineage)
    ));
    rows.push(proof(
        "seed",
        &p,
        &[(D::Observation, &observation), (D::Rule, &rule)],
    )?);
    let graph = Provenance::new("t", rows, 128)?;
    assert_eq!(graph.witness(&q, 128)?.proofs().len(), 4);
    assert_eq!(
        graph.affected(&source, 128)?,
        BTreeSet::from([&p, &q, &observation])
    );
    Ok(())
}

#[test]
fn exact_and_line_impacts_preserve_issuer_and_revision() -> Result<(), Error> {
    let first = pin(Kind::Source, "same")?;
    let second = Ref::new("t", "issuer", Kind::Source, "same", "v2")?;
    let other = Ref::new("t", "other", Kind::Source, "same", "v1")?;
    let a = pin(Kind::Observation, "a")?;
    let b = pin(Kind::Observation, "b")?;
    let c = pin(Kind::Observation, "c")?;
    let mut rows = Vec::new();
    for (out, source) in [(&a, &first), (&b, &second), (&c, &other)] {
        rows.push(proof(out.key(), out, &[(DependencyRole::Source, source)])?);
    }
    let graph = Provenance::new("t", rows, 64)?;
    assert_eq!(graph.affected(&first, 64)?, BTreeSet::from([&a]));
    assert_eq!(
        graph.affected_line(first.stable(), 64)?,
        BTreeSet::from([&a, &b])
    );
    assert_eq!(
        graph.affected_line(other.stable(), 64)?,
        BTreeSet::from([&c])
    );
    let foreign = Ref::new("x", "issuer", Kind::Source, "same", "v1")?;
    assert_eq!(graph.affected(&foreign, 64), Err(Error::Scope));
    assert!(matches!(graph.witness(&foreign, 64), Err(Error::Scope)));
    Ok(())
}

#[test]
fn malformed_dangling_and_duplicate_proofs_are_refused() -> Result<(), Error> {
    use DependencyRole as D;
    let source = pin(Kind::Source, "s")?;
    let observation = pin(Kind::Observation, "o")?;
    let derived = pin(Kind::DerivedKnowledge, "answer")?;
    let foreign = Ref::new("other", "issuer", Kind::Source, "s", "v1")?;
    assert_eq!(
        Dependency::new(D::NegativeRead, source.clone()),
        Err(Error::InvalidTuple)
    );
    assert_eq!(
        Dependency::new(D::Model, observation.clone()),
        Err(Error::InvalidTuple)
    );
    assert_eq!(
        proof("bad", &observation, &[(D::Source, &foreign)]),
        Err(Error::Scope)
    );
    assert_eq!(
        proof("bad", &observation, &[(D::Control, &source)]),
        Err(Error::InvalidLineage)
    );
    assert_eq!(
        proof("bad", &derived, &[(D::Observation, &observation)]),
        Err(Error::InvalidLineage)
    );
    let proof_one = proof("one", &observation, &[(D::Source, &source)])?;
    assert!(matches!(
        Provenance::new("t", vec![proof_one.clone()], 1),
        Err(Error::Budget)
    ));
    assert!(matches!(
        Provenance::new("t", vec![proof_one.clone(), proof_one], 32),
        Err(Error::Conflict)
    ));
    let missing = proof(
        "two",
        &pin(Kind::Assertion, "claim")?,
        &[(D::Observation, &observation)],
    )?;
    assert!(matches!(
        Provenance::new("t", vec![missing], 32),
        Err(Error::Unavailable)
    ));
    Ok(())
}

#[test]
fn reverse_is_the_transpose_of_witness_membership_for_every_diamond()
-> Result<(), Error> {
    use DependencyRole as D;
    let left = pin(Kind::Source, "l")?;
    let right = pin(Kind::Source, "r")?;
    let a = pin(Kind::Observation, "a")?;
    let b = pin(Kind::Observation, "b")?;
    let x = pin(Kind::Assertion, "x")?;
    let y = pin(Kind::Assertion, "y")?;
    for mask in 0..16 {
        let mut rows = vec![
            proof("a", &a, &[(D::Source, &left)])?,
            proof("b", &b, &[(D::Source, &right)])?,
        ];
        for (bit, out, input) in
            [(1, &x, &a), (2, &x, &b), (4, &y, &a), (8, &y, &b)]
        {
            if mask & bit != 0 {
                rows.push(proof(
                    &bit.to_string(),
                    out,
                    &[(D::Observation, input)],
                )?);
            }
        }
        let outputs = rows
            .iter()
            .map(|p| p.output().clone())
            .collect::<BTreeSet<_>>();
        let graph = Provenance::new("t", rows, 128)?;
        for source in [&left, &right] {
            let impacted = graph.affected(source, 128)?;
            for out in &outputs {
                assert_eq!(
                    impacted.contains(out),
                    graph.witness(out, 128)?.references().contains(source)
                );
            }
        }
    }
    Ok(())
}

#[test]
fn evidence_alias_cannot_hide_its_provenance() -> Result<(), Error> {
    use DependencyRole as D;
    let a = pin(Kind::Observation, "a")?;
    let b = pin(Kind::Observation, "b")?;
    let first = pin(Kind::Source, "first")?;
    let second = pin(Kind::Source, "second")?;
    let manifest = pin(Kind::Evidence, "a")?;
    let origin = proof("a", &a, &[(D::Source, &first)])?;
    let hidden =
        proof("b", &b, &[(D::Source, &second), (D::Control, &manifest)])?;
    assert!(matches!(
        Provenance::new("t", vec![hidden, origin.clone()], 32),
        Err(Error::Unavailable)
    ));
    let complete = proof(
        "b",
        &b,
        &[
            (D::Source, &second),
            (D::Control, &manifest),
            (D::Control, &a),
        ],
    )?;
    let graph = Provenance::new("t", vec![complete, origin], 32)?;
    assert!(graph.witness(&b, 32)?.references().contains(&first));
    assert!(graph.affected(&first, 32)?.contains(&b));
    Ok(())
}

#[test]
fn recursive_seed_expands_once_but_remains_a_consumer() -> Result<(), Error> {
    use DependencyRole as D;
    let source = pin(Kind::Source, "capture")?;
    let reading = pin(Kind::Observation, "reading")?;
    let a = pin(Kind::Assertion, "a")?;
    let b = pin(Kind::Assertion, "b")?;
    let result = pin(Kind::Hypothesis, "result")?;
    let graph = Provenance::new(
        "t",
        vec![
            proof("obs", &reading, &[(D::Source, &source)])?,
            proof("seed", &a, &[(D::Observation, &reading)])?,
            proof("feedback", &a, &[(D::Premise, &b)])?,
            proof("link", &b, &[(D::Premise, &a)])?,
            proof("report", &result, &[(D::Premise, &b)])?,
        ],
        64,
    )?;
    // One seed and three edges, including the return edge to a.
    let expected = BTreeSet::from([&a, &b, &result]);
    assert_eq!(graph.affected(&a, 64)?, expected);
    assert_eq!(graph.affected(&a, 3), Err(Error::Budget));
    assert_eq!(graph.affected(&a, 4)?, expected);
    Ok(())
}

#[test]
fn line_invalidation_visits_each_revision_posting_once() -> Result<(), Error> {
    use DependencyRole as D;
    let source = pin(Kind::Source, "capture")?;
    let claim = pin(Kind::Assertion, "claim")?;
    let report = pin(Kind::Hypothesis, "report")?;
    let revisions = (0..4)
        .map(|v| {
            Ref::new("t", "issuer", Kind::Observation, "x", &v.to_string())
        })
        .collect::<Result<Vec<_>, _>>()?;
    let last = revisions.last().ok_or(Error::Unavailable)?;

    // All 64 chronological dependency graphs on four successive readings.
    for mask in 0_u8..64 {
        let mut rows = vec![
            proof("claim", &claim, &[(D::Observation, last)])?,
            proof("report", &report, &[(D::Premise, &claim)])?,
        ];
        let mut expected = BTreeSet::from([&claim, &report]);
        let mut seeds = BTreeSet::from([last]);
        let mut bit = 1_u8;
        let mut edges = 2;
        for (index, reading) in revisions.iter().enumerate() {
            let mut roles = vec![(D::Source, &source)];
            for prior in revisions.iter().take(index) {
                if mask & bit != 0 {
                    roles.push((D::Control, prior));
                    seeds.insert(prior);
                    expected.insert(reading);
                    edges += 1;
                }
                bit <<= 1;
            }
            rows.push(proof(reading.revision(), reading, &roles)?);
        }
        let graph = Provenance::new("t", rows, 128)?;
        let budget = seeds.len() + edges;
        // A single revision must still expand other revisions on its line.
        // Acyclicity excludes the empty path from the forward oracle.
        for seed in &revisions {
            let impacted = graph.affected(seed, budget)?;
            for output in revisions.iter().chain([&claim, &report]) {
                let witness = graph.witness(output, 128)?;
                assert_eq!(
                    impacted.contains(output),
                    seed != output && witness.references().contains(seed)
                );
            }
        }
        assert_eq!(graph.affected_line(last.stable(), 128)?, expected);
        assert_eq!(
            graph.affected_line(last.stable(), budget - 1),
            Err(Error::Budget)
        );
        assert_eq!(
            graph.affected_line(last.stable(), budget),
            Ok(expected),
            "mask {mask}, budget {budget}"
        );
    }
    Ok(())
}
