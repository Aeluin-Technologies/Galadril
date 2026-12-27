//! Characterization of the pinned finite GOL profile on synthetic inputs.

use galadril_ontology::deduction::{Certificate, Error, Rule, RuleId};
use galadril_ontology::knowledge::Status;
use galadril_ontology::rules;

use super::*;

fn status(program: &Program, model: &Model) -> Result<Status> {
    let present = |sign| program.atom("Reach", &["A", "D"], sign);
    Ok(Status::from_bits(
        model.contains(present(Polarity::Support)?),
        model.contains(present(Polarity::Refute)?),
    ))
}

#[test]
fn diamond_loses_one_grounding_before_losing_the_answer() -> Result<()> {
    let program = Program::compile(PATHS)?;
    let ab = edge(&program, "A", "B")?;
    let bd = edge(&program, "B", "D")?;
    let ac = edge(&program, "A", "C")?;
    let cd = edge(&program, "C", "D")?;
    let target = program.atom("Reach", &["A", "D"], Polarity::Support)?;
    let opposing = program.atom("Edge", &["A", "D"], Polarity::Refute)?;
    let mut trial = Trial::new(&program)?;

    for (facts, expected, alternatives) in [
        (vec![ab, bd], Status::Supported, 1),
        (vec![ab, bd, ac, cd], Status::Supported, 2),
        (vec![ab, bd, ac, cd, opposing], Status::Conflicting, 2),
        (vec![ab, ac, cd, opposing], Status::Conflicting, 1),
        (vec![ab, ac, opposing], Status::Refuted, 0),
        (vec![ab, ac], Status::Unknown, 0),
    ] {
        trial.advance(&program, &facts, false)?;
        assert_eq!(status(&program, &trial.model)?, expected);
        let matching = program.rules().iter().filter(|rule| {
            rule.head() == target &&
                trial.model.supports().contains(&rule.id())
        });
        assert_eq!(matching.count(), alternatives);
    }
    Ok(())
}

#[test]
fn last_root_withdrawal_cannot_leave_a_self_supporting_cycle() -> Result<()> {
    let program = Program::compile(PATHS)?;
    let ab = edge(&program, "A", "B")?;
    let bd = edge(&program, "B", "D")?;
    let db = edge(&program, "D", "B")?;
    let mut trial = Trial::new(&program)?;
    trial.advance(&program, &[ab, bd, db], true)?;
    assert_eq!(status(&program, &trial.model)?, Status::Supported);
    trial.advance(&program, &[bd, db], false)?;
    assert_eq!(status(&program, &trial.model)?, Status::Unknown);
    assert!(!trial.model.contains(program.atom(
        "Reach",
        &["A", "B"],
        Polarity::Support,
    )?));
    trial.advance(&program, &[], false)?;
    assert!(trial.model.atoms().is_empty());
    assert!(trial.model.supports().is_empty());
    Ok(())
}

#[test]
fn shorter_proof_replaces_a_still_enabled_witness() -> Result<()> {
    let program = Program::compile(PATHS)?;
    let ab = edge(&program, "A", "B")?;
    let bd = edge(&program, "B", "D")?;
    let ad = edge(&program, "A", "D")?;
    let target = program.atom("Reach", &["A", "D"], Polarity::Support)?;
    let mut trial = Trial::new(&program)?;
    for (facts, witness) in [
        (vec![ab, bd], "step"),
        (vec![ab, bd, ad], "seed"),
        (vec![ab, bd], "step"),
    ] {
        trial.advance(&program, &facts, false)?;
        let canonical = trial.recover()?;
        let steps = canonical.certificate().steps();
        let rule = program
            .rules()
            .iter()
            .find(|rule| rule.head() == target && steps.contains(&rule.id()))
            .context("missing target")?;
        assert_eq!(
            program.origin(rule.id()).context("origin")?.rule(),
            witness
        );
    }
    Ok(())
}

#[test]
fn changed_rules_require_independent_evaluation() -> Result<()> {
    let program = Program::compile(PATHS)?;
    let mut trial = Trial::new(&program)?;
    trial.advance(
        &program,
        &[edge(&program, "A", "B")?, edge(&program, "B", "D")?],
        false,
    )?;
    assert_eq!(status(&program, &trial.model)?, Status::Supported);
    let revised = Program::compile(DIRECT)?;
    let next = snapshot(
        &revised,
        3,
        &[edge(&revised, "A", "B")?, edge(&revised, "B", "D")?],
    )?;
    assert_eq!(trial.model.revise(&next).err(), Some(Error::Scope));
    assert_eq!(status(&revised, &cold(&next)?)?, Status::Unknown);
    let spoof = Snapshot::new(
        Scope::new(TENANT, program.digest()?, 3)?,
        &[],
        revised.rules(),
    )?;
    assert_eq!(trial.model.revise(&spoof).err(), Some(Error::Scope));
    Ok(())
}

#[test]
fn reject_invalid_inputs_replay_and_unsupported_revisions() -> Result<()> {
    let program = Program::compile(PATHS)?;
    let ab = edge(&program, "A", "B")?;
    let derived = program.atom("Reach", &["A", "B"], Polarity::Support)?;
    let current = snapshot(&program, 1, &[ab])?;
    let model = cold(&current)?;
    assert_eq!(
        program.snapshot(current.scope(), &[derived]).err(),
        Some(rules::Error::Input)
    );
    assert_eq!(
        program.snapshot(current.scope(), &[ab, ab]).err(),
        Some(rules::Error::Duplicate)
    );
    assert_eq!(Rule::new(RuleId(0), &[], ab).err(), Some(Error::Limit));
    for (tenant, revision) in [(TENANT, 1), (TENANT, 3), ([9; 32], 2)] {
        let scope = Scope::new(tenant, program.digest()?, revision)?;
        assert_eq!(
            model.revise(&program.snapshot(scope, &[ab])?).err(),
            Some(Error::Scope)
        );
    }
    let empty = Certificate::new(current.scope(), &[])?;
    assert_eq!(
        deduction::verify(&current, &empty).err(),
        Some(Error::Proof)
    );
    let bytes = certification::encode(pin()?, &model)?;
    let other = snapshot(&program, 1, &[])?;
    assert_eq!(
        certification::verify(pin()?, &other, &bytes).err(),
        Some(Error::Scope)
    );
    Ok(())
}

#[test]
fn ten_thousand_mixed_histories() -> Result<()> {
    let report = run(false)?;
    assert_eq!(report.histories, 10_000);
    assert_eq!(report.restarts, 10_000);
    assert_eq!(report.transitions, 10_000 * STEPS);
    Ok(())
}

#[test]
fn export_preserves_both_active_diamond_groundings_and_the_negative()
-> Result<()> {
    let program = Program::compile(PATHS)?;
    let opposing = program.atom("Edge", &["A", "D"], Polarity::Refute)?;
    let facts = [
        edge(&program, "A", "B")?,
        edge(&program, "A", "C")?,
        edge(&program, "B", "D")?,
        edge(&program, "C", "D")?,
        opposing,
    ];
    let model = cold(&snapshot(&program, 1, &facts)?)?;
    let masks = corpus::masks(&program, &model)?;
    let edges = (1 << 1) | (1 << 2) | (1 << 7) | (1 << 11);
    assert_eq!(masks.edge, edges);
    assert_eq!(masks.opposed, 1 << 3);
    assert_eq!(masks.reach, edges | (1 << 3));
    assert_eq!(masks.refuted, 1 << 3);
    assert_eq!(masks.extensions, (1 << 7) | (1 << 11));
    Ok(())
}
