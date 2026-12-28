//! An independent two-record control. The original population and its
//! number of linked draws are never inputs to this solve.
use li_core::partition::{Prior, Profile, Selection};
use li_core::population::{Budget, PopulationPin};
use li_core::scoped::{Generation, Kind};
use li_inference::population::sample;
use li_storage::ledger::population::{Manifest, Revision};
use li_storage::ledger::proposals::Right;

use super::owner::allows;
use super::population::PopulationOwner;
use super::{Owner, Test, fixture, reference};

/// One synthetic booking from the trusted, outcome-blind measurement host.
/// The two hashes name the input and the independently fitted artifact.
pub(super) struct Booking<'a> {
    pub(super) input: &'a str,
    pub(super) model: &'a str,
    pub(super) score: f64,
    pub(super) seed: u64,
}

pub(crate) fn independent() -> Test<PopulationOwner> {
    solve(None)
}

pub(super) fn solve(booking: Option<&Booking<'_>>) -> Test<PopulationOwner> {
    let source = fixture()?;
    let mut gate = Owner::new(&source)?;
    let active = gate.current.try_borrow()?;
    for right in [Right::Read, Right::Contribute, Right::Influence] {
        if !allows(&active, right)? {
            return Err("unavailable booking".into());
        }
    }
    let pin = |kind, key: &str| match booking {
        None => reference("tenantA", kind, key),
        Some(row) => {
            reference("tenantA", kind, &format!("{key}-{}", row.input))
        },
    };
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
            discount_ppm: if booking.is_some() { 0 } else { 500_000 },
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
            seed: booking.map_or(20261228, |row| row.seed),
            work: 100_000_000,
            bytes: 8 << 20,
        },
    };
    let mut basis = source.basis;
    let score = basis.scores.first_mut().ok_or("missing pair")?;
    if let Some(row) = booking {
        if !(row.score > 0.0 && row.score < 1.0) {
            return Err("unavailable comparison".into());
        }
        basis.evidence = vec![pin(Kind::Root, "comparison")?];
        basis.dependencies =
            vec![reference("tenantA", Kind::Model, row.model)?];
        basis.population = "closed two-entrant booking".into();
        basis.assumptions =
            "complete receipt, distinct bookings, fixed training artifact"
                .into();
        basis.calibration_limits =
            "development logistic model, no calibration guarantee".into();
        basis.policy = "split-registers-development-v1".into();
        score.rule = "booking-roster".into();
        score.probability = row.score;
        score.log_potential = row.score.ln() - (-row.score).ln_1p();
        score.log2_odds = score.log_potential / std::f64::consts::LN_2;
        if !score.consistent() {
            return Err("inconsistent comparison".into());
        }
    }
    let candidates = vec![(0, 1)];
    // The pinned policy borrow excludes revocation throughout this
    // synchronous solve. Bound the duration of that grant as well.
    let start = std::time::Instant::now();
    let report = sample(
        selection,
        2,
        manifest.background,
        &[(0, 1, score.log_potential)],
        &candidates,
        manifest.budget,
        || start.elapsed() < std::time::Duration::from_secs(10),
    )?;
    drop(active);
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
    gate.approved.basis = reviewed.basis.clone();
    gate.approved.basis.dependencies.push(m.model.clone());
    gate.expected_roots = 5;
    Ok(PopulationOwner { reviewed, gate })
}
