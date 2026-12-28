//! An independent two-record control. The original population and its
//! number of linked draws are never inputs to this solve.
use li_core::partition::{Prior, Profile, Selection};
use li_core::population::{Budget, PopulationPin};
use li_core::scoped::{Generation, Kind};
use li_inference::population::sample;
use li_storage::ledger::population::{Manifest, Revision};

use super::population::PopulationOwner;
use super::{Owner, Test, fixture, reference};

pub(crate) fn independent() -> Test<PopulationOwner> {
    let source = fixture()?;
    let mut gate = Owner::new(&source)?;
    let pin = |kind, key| reference("tenantA", kind, key);
    let definition =
        source.generation.definition().ok_or("missing definition")?;
    let scope = source.generation.scope().clone();
    let generation =
        Generation::new(scope.clone(), pin(Kind::Generation, "pair-panel")?)?
            .with_definition(
                definition.clone(),
                "gol-scientific-read-v1",
                1,
            )?;
    let selection = Selection {
        profile: Profile::default(),
        prior: Prior::MicroEp {
            lambda_ppm: 500_000,
            discount_ppm: 500_000,
        },
    };
    let manifest = Manifest {
        generation,
        operation: pin(Kind::Operation, "pair-run")?,
        question: pin(Kind::Identity, "pair-question")?,
        previous: None,
        valid_from: 0,
        valid_until: 100,
        observations: vec![
            pin(Kind::Observation, "r-0")?,
            pin(Kind::Observation, "r-1")?,
        ],
        existing: vec![],
        assignment: vec![None; 2],
        model: PopulationPin::new(selection, 2)?.reference(&scope)?,
        background: -0.5,
        budget: Budget {
            chains: 2,
            burn: 32,
            draws: 64,
            seed: 20261228,
            work: 100_000_000,
            bytes: 8 << 20,
        },
    };
    let basis = source.basis;
    let score = basis.scores.first().ok_or("missing pair")?;
    let candidates = vec![(0, 1)];
    let report = sample(
        selection,
        2,
        manifest.background,
        &[(0, 1, score.log_potential)],
        &candidates,
        manifest.budget,
        || true,
    )?;
    let reviewed = Revision {
        manifest,
        basis,
        candidates,
        report,
        unresolved: vec![],
        noise: vec![],
    };
    reviewed.validate()?;

    // LI's GOL fixture uses the legacy owner only to name the run and
    // enumerate ordered roots. The transfer authority checks the entire
    // population revision, including the new generation and operation.
    let m = &reviewed.manifest;
    gate.approved.operation = m.operation.clone();
    gate.approved.question = m.question.clone();
    gate.approved.generation = m.generation.clone();
    gate.approved.observations = m.observations.clone();
    gate.approved.basis.dependencies.push(m.model.clone());
    gate.expected_roots = 5;
    Ok(PopulationOwner { reviewed, gate })
}
