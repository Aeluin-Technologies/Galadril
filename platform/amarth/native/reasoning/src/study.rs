//! Paired, independent confirmation blocks for one frozen target.

use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{CheckedGraph, Domain, Revision, Role, Scope, VariableId};

use crate::diagnostics::compare;
use crate::gain::contrasts;
use crate::review::review;
use crate::{Alternative, Comparison, Error, Gain, Measurement, Review};

/// Audited design attestation from the study owner.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Support {
    /// Independent matched units, complete observations, overlap and fair
    /// untied signs under the respective nulls. No target intervention.
    Matched,
    /// Missing match, overlap, dependence justification or power plan.
    Unverified,
}

/// One paired unit, in the same declared measurement scale throughout.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Block {
    /// Immutable authorized block in the study manifest.
    pub unit: Revision,
    /// Original environment reading or corresponding frozen prediction.
    pub reference: f64,
    /// Held-out environment reading or corresponding frozen prediction.
    pub challenge: f64,
}

/// All competing fits are frozen before confirmation data are opened.
#[derive(Clone, Debug)]
pub struct Model {
    /// Bound target and study cut.
    pub target: VariableId,
    /// Structural premise at fit time.
    pub graph: Revision,
    /// Immutable fit and training pipeline.
    pub fit: Revision,
    /// Complete training and tuning unit manifest.
    pub training: Vec<Revision>,
    /// Prespecified measured predictors.
    pub predictors: Vec<VariableId>,
    /// One frozen prediction pair per confirmation unit.
    pub predictions: Vec<Block>,
}

/// One target and its complete prespecified testing family.
#[derive(Clone, Debug)]
pub struct Design {
    /// Observed scalar target with study and cut.
    pub target: VariableId,
    /// Immutable graph premise.
    pub graph: Revision,
    /// Pins split, observed blocks, fit list, common units, assumptions,
    /// environment assignment and available measurements.
    pub manifest: Revision,
    /// Reference environment.
    pub reference: Revision,
    /// Comparison environment.
    pub challenge: Revision,
    /// Matched design attestation.
    pub support: Support,
    /// Independently admitted options with prespecified integer acquisition
    /// costs.
    pub measurements: Vec<(Measurement, u32)>,
}

/// A private discrepancy receipt. Every tested fit and alternative counts
/// toward the release obligations, including those with no rejection.
#[derive(Clone, Debug, PartialEq)]
pub struct Report {
    /// Target and study.
    pub target: VariableId,
    /// Frozen experiment manifest for replay.
    pub manifest: Revision,
    /// All fitted nulls with signs, localization and family-adjusted
    /// evidence.
    pub evidence: BTreeMap<Revision, Comparison>,
    /// Predictor sets indexed by the same fit pins.
    pub predictors: BTreeMap<Revision, BTreeSet<VariableId>>,
    /// Nested predictive comparisons including failed improvements.
    pub gains: Vec<Gain>,
    /// Compatible stories for a rejection. These are unranked possibilities.
    pub alternatives: &'static [Alternative],
    /// Abstention or an observational follow-up request.
    pub review: Review,
}

fn index(
    scope: Scope,
    blocks: &[Block],
) -> Result<BTreeMap<Revision, &Block>, Error> {
    if !(1..=512).contains(&blocks.len()) {
        return Err(Error::Budget);
    }
    let mut indexed = BTreeMap::new();
    let mut units = BTreeSet::new();
    for block in blocks {
        if block.unit.scope() != scope {
            return Err(Error::Binding);
        }
        if !block.reference.is_finite() || !block.challenge.is_finite() {
            return Err(Error::InvalidValue);
        }
        if !units.insert(block.unit.key()) {
            return Err(Error::Duplicate);
        }
        indexed.insert(block.unit, block);
    }
    Ok(indexed)
}

fn check_design(graph: &CheckedGraph, design: &Design) -> Result<(), Error> {
    let scope = graph.study().scope();
    if design.graph != graph.revision() ||
        [design.reference, design.challenge, design.manifest]
            .iter()
            .any(|r| r.scope() != scope)
    {
        return Err(Error::Binding);
    }
    let target = graph.variable(design.target).ok_or(Error::Binding)?;
    if !matches!(target.role(), Role::Observed | Role::Proxy) ||
        target.domain() != Domain::Real ||
        design.support != Support::Matched ||
        design.reference.key() == design.challenge.key()
    {
        return Err(Error::Design);
    }
    if design.measurements.len() > 4 {
        return Err(Error::Budget);
    }
    let mut seen = BTreeSet::new();
    for (test, _) in &design.measurements {
        if !seen.insert(test) {
            return Err(Error::Duplicate);
        }
    }
    Ok(())
}

fn check_model(
    graph: &CheckedGraph,
    design: &Design,
    model: &Model,
    held: &BTreeSet<u64>,
    common: &mut Option<BTreeMap<u64, u64>>,
) -> Result<BTreeSet<VariableId>, Error> {
    if model.target != design.target ||
        model.graph != design.graph ||
        model.fit.scope() != graph.study().scope()
    {
        return Err(Error::Binding);
    }
    if !(1..=65536).contains(&model.training.len()) ||
        model.predictors.len() > 128
    {
        return Err(Error::Budget);
    }
    let mut training = BTreeMap::new();
    for unit in &model.training {
        if unit.scope() != graph.study().scope() {
            return Err(Error::Binding);
        }
        if held.contains(&unit.key()) {
            return Err(Error::Design);
        }
        if training.insert(unit.key(), unit.generation()).is_some() {
            return Err(Error::Duplicate);
        }
    }
    if let Some(previous) = common {
        if *previous != training {
            return Err(Error::Design);
        }
    } else {
        *common = Some(training);
    }
    let mut predictors = BTreeSet::new();
    for &id in &model.predictors {
        let variable = graph.variable(id).ok_or(Error::Binding)?;
        if id == design.target ||
            !matches!(variable.role(), Role::Observed | Role::Proxy) ||
            id.tick() > design.target.tick()
        {
            return Err(Error::Design);
        }
        if !predictors.insert(id) {
            return Err(Error::Duplicate);
        }
    }
    Ok(predictors)
}

/// Challenge all frozen fits on the same independent matched blocks.
///
/// Evaluate the live continuation predicate before work, between fits and
/// before returning private results. The owner still fences publication.
/// Host admission must resolve every handle against the manifest and check
/// that the family, training sets and split are complete.
///
/// # Errors
/// Refuses invalid bindings, duplicated units, leakage, unsupported or
/// oversized designs, numerical failures and a withdrawn continuation.
pub fn challenge(
    graph: &CheckedGraph,
    design: &Design,
    observed: &[Block],
    models: &[Model],
    mut live: impl FnMut() -> bool,
) -> Result<Report, Error> {
    if !live() {
        return Err(Error::Cancelled);
    }
    if !(1..=32).contains(&models.len()) {
        return Err(Error::Budget);
    }
    check_design(graph, design)?;
    let scope = graph.study().scope();
    let data = index(scope, observed)?;
    let held = data.keys().map(|r| r.key()).collect();
    let count = u32::try_from(models.len()).map_err(|_| Error::Budget)?;
    let mut evidence = BTreeMap::new();
    let mut predictors = BTreeMap::new();
    let mut losses = BTreeMap::new();
    let mut common = None;
    for model in models {
        if !live() {
            return Err(Error::Cancelled);
        }
        let inputs = check_model(graph, design, model, &held, &mut common)?;
        if predictors.insert(model.fit, inputs).is_some() {
            return Err(Error::Duplicate);
        }
        let predicted = index(scope, &model.predictions)?;
        if !data.keys().eq(predicted.keys()) {
            return Err(Error::Binding);
        }
        let residuals = data.values().zip(predicted.values()).map(|(y, p)| {
            (y.reference - p.reference, y.challenge - p.challenge)
        });
        let values =
            residuals.clone().map(|(a, b)| a.abs() + b.abs()).collect();
        evidence.insert(model.fit, compare(residuals, count)?);
        losses.insert(model.fit, values);
    }
    let gains = contrasts(&predictors, &losses, count, &mut live)?;
    let (review, alternatives) = review(
        design.graph,
        evidence.values().copied(),
        &design.measurements,
        &gains,
    );
    if !live() {
        return Err(Error::Cancelled);
    }
    Ok(Report {
        manifest: design.manifest,
        target: design.target,
        evidence,
        predictors,
        gains,
        alternatives,
        review,
    })
}
