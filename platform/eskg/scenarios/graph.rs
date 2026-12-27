//! Distinct owner-supplied structural evidence graphs, separate from GOL
//! truth.

use eskg_core::{
    Dependency, DependencyRole as Role, Error, Justification, Kind,
    Provenance, Ref,
};

use crate::{Change, Result, Shape, item};

fn proof(
    output: Ref,
    evidence: u32,
    inputs: Vec<(Role, Ref)>,
) -> Result<Justification> {
    at_cut(output, evidence, inputs, 1)
}

fn at_cut(
    output: Ref,
    evidence: u32,
    inputs: Vec<(Role, Ref)>,
    cut: u64,
) -> Result<Justification> {
    let activity = match output.kind() {
        Kind::Observation => 15,
        Kind::Hypothesis => 22,
        Kind::DerivedKnowledge => 18,
        _ => 21,
    };
    Justification::new(
        item(Kind::Evidence, evidence, cut)?,
        output,
        item(Kind::Activity, activity, cut)?,
        inputs
            .into_iter()
            .map(|(role, pin)| Dependency::new(role, pin))
            .collect::<Result<_>>()?,
    )
}

fn visible(index: &Provenance, result: &Ref, revoked: &Ref) -> Result<()> {
    if index.witness(result, 512)?.references().contains(revoked) {
        return Err(Error::Denied);
    }
    Ok(())
}

pub(super) fn exercise(shape: Shape) -> Result<Vec<Justification>> {
    use Kind::*;
    use Role::{
        Competitor, Control, Observation as Observed, Premise, Rule,
        Source as Origin,
    };
    let src = item(Source, 1, 1)?;
    let obs = item(Observation, 2, 1)?;
    let claim = item(Assertion, 3, 1)?;
    let contrary = item(Assertion, 4, 1)?;
    let other = item(Observation, 6, 1)?;
    let result = item(DerivedKnowledge, 9, 1)?;
    let mut proofs = vec![
        proof(obs.clone(), 30, vec![(Origin, src.clone())])?,
        proof(other.clone(), 31, vec![(Origin, item(Source, 5, 1)?)])?,
        proof(claim.clone(), 32, vec![(Observed, obs.clone())])?,
        proof(contrary.clone(), 33, vec![(Observed, other.clone())])?,
    ];
    let mut inputs = vec![
        (Premise, claim.clone()),
        (Premise, contrary.clone()),
        (Rule, item(Definition, 20, 1)?),
    ];
    for n in [7, 8] {
        let rival = item(Hypothesis, n, 1)?;
        proofs.push(proof(
            rival.clone(),
            n + 30,
            vec![
                (Observed, obs.clone()),
                (Role::Model, item(Definition, 23, 1)?),
            ],
        )?);
        inputs.push((Competitor, rival));
    }

    let branch = item(Assertion, 24, 1)?;
    let hidden = item(Source, 25, 1)?;
    match shape {
        Shape::Chain => {},
        Shape::Diamond => {
            proofs.push(proof(
                branch.clone(),
                40,
                vec![(Observed, obs.clone())],
            )?);
            inputs.push((Control, branch.clone()));
        },
        Shape::Duplicate => inputs.push((Premise, claim.clone())),
        Shape::Alternatives => {
            proofs.push(proof(
                claim.clone(),
                40,
                vec![(Observed, item(Observation, 26, 1)?)],
            )?);
            proofs.push(proof(
                item(Observation, 26, 1)?,
                41,
                vec![(Origin, item(Source, 27, 1)?)],
            )?);
        },
        Shape::Orphan | Shape::Seeded => {
            proofs.push(proof(
                branch.clone(),
                40,
                vec![(Premise, claim.clone())],
            )?);
            proofs.push(proof(
                claim.clone(),
                41,
                vec![(Premise, branch.clone())],
            )?);
            if shape == Shape::Seeded {
                proofs.push(proof(
                    branch.clone(),
                    42,
                    vec![(Observed, other.clone())],
                )?);
            }
            let withdrawn = item(Evidence, 32, 1)?;
            let residual = proofs
                .iter()
                .filter(|p| p.id() != &withdrawn)
                .cloned()
                .collect();
            let after = Provenance::new("tenant", residual, 512);
            if shape == Shape::Seeded {
                assert!(
                    after?.witness(&claim, 512)?.references().contains(&other)
                );
            } else {
                assert!(matches!(after, Err(Error::InvalidLineage)));
            }
        },
        Shape::Roles => {
            let relation = item(Relation, 10, 1)?;
            proofs.push(proof(
                relation.clone(),
                40,
                vec![
                    (Observed, obs.clone()),
                    (Control, item(Entity, 12, 1)?),
                    (Control, item(Entity, 13, 1)?),
                    (Control, item(Event, 14, 1)?),
                ],
            )?);
            inputs.push((Control, relation));
        },
        Shape::Fanout => {
            for n in 50..55 {
                let reading = item(Observation, n, 1)?;
                proofs.push(proof(
                    reading.clone(),
                    n,
                    vec![(Origin, src.clone())],
                )?);
                inputs.push((Control, reading));
            }
        },
        Shape::Foreign => {
            // The rejected endpoint remains a private decision dependency.
            inputs.push((
                Control,
                Ref::new("tenant", "neighbor", Definition, "review", "1")?,
            ));
        },
        Shape::Hidden => {
            let reading = item(Observation, 26, 1)?;
            proofs.push(proof(
                reading.clone(),
                40,
                vec![(Origin, hidden.clone())],
            )?);
            proofs.push(proof(claim.clone(), 41, vec![(Observed, reading)])?);
        },
    }
    proofs.push(proof(result.clone(), 16, inputs)?);
    let provenance = Provenance::new("tenant", proofs.clone(), 512)?;
    let affected = provenance.affected(&src, 512)?;
    assert_eq!(affected, provenance.affected_line(src.stable(), 512)?);
    for mandatory in [&obs, &claim, &result] {
        assert!(affected.contains(mandatory));
    }
    assert!(!affected.contains(&contrary));
    for n in [20, 23] {
        assert!(
            provenance
                .affected(&item(Definition, n, 1)?, 512)?
                .contains(&result)
        );
    }
    if shape == Shape::Diamond {
        assert!(affected.contains(&branch));
    }
    if shape == Shape::Alternatives {
        assert!(
            provenance
                .affected(&item(Source, 27, 1)?, 512)?
                .contains(&claim)
        );
    }
    assert_eq!(visible(&provenance, &result, &src), Err(Error::Denied));
    assert_eq!(
        visible(&provenance, &result, &hidden).is_err(),
        shape == Shape::Hidden
    );
    let witness = provenance.witness(&result, 512)?;
    assert!(witness.references().contains(&item(Source, 5, 1)?));
    assert_eq!(
        witness
            .proofs()
            .iter()
            .filter(|p| p.output() == &claim)
            .count(),
        if matches!(
            shape,
            Shape::Alternatives |
                Shape::Seeded |
                Shape::Orphan |
                Shape::Hidden
        ) {
            2
        } else {
            1
        }
    );
    if shape == Shape::Duplicate {
        assert_eq!(
            witness
                .proofs()
                .iter()
                .filter(|p| p.output() == &result)
                .flat_map(|p| p.inputs())
                .filter(|d| d.reference() == &claim)
                .count(),
            2
        );
    }
    if shape == Shape::Fanout {
        assert_eq!(
            affected.iter().filter(|r| r.kind() == Observation).count(),
            6
        );
    }
    Ok(proofs)
}

/// Keep both sets of proof occurrences. A retirement remains explained by
/// the original witness and the journal transition, without a new fact.
pub(super) fn extend(
    proofs: &mut Vec<Justification>,
    change: Change,
    conflict: bool,
) -> Result<()> {
    use Kind::*;
    if change == Change::Withdraw {
        return Ok(());
    }
    let report = item(Observation, 2, 2)?;
    let mut add = |output, id, inputs| -> Result<()> {
        proofs.push(at_cut(output, id, inputs, 2)?);
        Ok(())
    };
    add(
        report.clone(),
        30,
        vec![(Role::Source, item(Source, 1, 2)?)],
    )?;
    let claim = if change == Change::Partial {
        add(
            item(Assertion, 31, 1)?,
            34,
            vec![(Role::Observation, report.clone())],
        )?;
        item(Assertion, 32, 1)?
    } else {
        item(Assertion, 3, 2)?
    };
    add(claim.clone(), 32, vec![(Role::Observation, report.clone())])?;
    let contrary = if matches!(change, Change::Model | Change::Ontology) {
        let fresh = item(Observation, 6, 2)?;
        add(
            fresh.clone(),
            31,
            vec![(
                Role::Source,
                item(
                    Source,
                    5,
                    if change == Change::Ontology { 2 } else { 1 },
                )?,
            )],
        )?;
        let contrary = item(Assertion, 4, 2)?;
        add(contrary.clone(), 33, vec![(Role::Observation, fresh)])?;
        contrary
    } else {
        item(Assertion, 4, 1)?
    };
    let mut inputs = vec![
        (Role::Premise, claim),
        (Role::Premise, contrary),
        (
            Role::Rule,
            item(Definition, 20, if change == Change::Rule { 2 } else { 1 })?,
        ),
    ];
    for n in [7, 8] {
        let rival = item(Hypothesis, n, 2)?;
        add(
            rival.clone(),
            n + 30,
            vec![
                (Role::Observation, report.clone()),
                (
                    Role::Model,
                    item(
                        Definition,
                        23,
                        if change == Change::Model { 2 } else { 1 },
                    )?,
                ),
            ],
        )?;
        inputs.push((Role::Competitor, rival));
    }
    if conflict {
        add(item(DerivedKnowledge, 9, 2)?, 16, inputs)?;
    }
    Ok(())
}

/// Check every GOL evidence citation against its own producer occurrence.
/// Repeated uses of the same claim in a proof remain distinct inputs, while
/// the two cited reports each have one evidence identity.
pub(super) fn check_premises(
    proofs: &[Justification],
    links: &[Ref],
    cut: u64,
) -> Result<()> {
    use std::collections::BTreeSet;

    let output = item(Kind::DerivedKnowledge, 9, cut)?;
    let result = proofs
        .iter()
        .find(|p| p.output() == &output)
        .ok_or(Error::InvalidLineage)?;
    let required = result
        .inputs()
        .iter()
        .filter(|input| input.role() == Role::Premise)
        .map(Dependency::reference)
        .collect::<BTreeSet<_>>();
    let mut cited = BTreeSet::new();
    for link in links {
        let evidence = proofs
            .iter()
            .find(|p| p.id() == link)
            .ok_or(Error::InvalidLineage)?;
        if evidence.id() == result.id() || !cited.insert(evidence.output()) {
            return Err(Error::InvalidLineage);
        }
    }
    if required.is_empty() || cited != required {
        return Err(Error::InvalidLineage);
    }
    Ok(())
}

#[test]
fn self_citations_and_stale_cross_generation_links_are_rejected() -> Result<()>
{
    let mut proofs = exercise(Shape::Duplicate)?;
    extend(&mut proofs, Change::Model, true)?;
    let left = item(Kind::Evidence, 32, 2)?;
    let right = item(Kind::Evidence, 33, 2)?;
    check_premises(&proofs, &[left.clone(), right.clone()], 2)?;
    for invalid in [
        vec![item(Kind::Evidence, 16, 2)?],
        vec![left.clone(), item(Kind::Evidence, 33, 1)?],
        vec![item(Kind::Evidence, 32, 1)?, right],
        vec![left.clone(), left],
    ] {
        assert_eq!(
            check_premises(&proofs, &invalid, 2),
            Err(Error::InvalidLineage)
        );
    }
    Ok(())
}
