//! Direct finite observations under a separately reviewed study operation.

use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{CheckedGraph, Domain, Family, Revision, Role, VariableId};
use amarth_inference::{
    Error, Proof, Query, Sample, Verified, identify, verify,
};
use knowledge_contracts::{
    CohortRole as Use, Owner, Refused, Site, calculate,
};

use crate::{CohortSite, InvalidFrame, Outcome, Row, StudyPlan, stage};

/// Distinct operation profile. Ordinary cohort assembly cannot run it.
pub const BINARY_PROFILE: &str = "amarth.binary-intervention/1";

/// Required study-owner attestations. Each handle is resolved against
/// this operation's complete, immutable authenticated input manifest.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct CompleteDesign {
    /// Exact observational law and current sample manifest.
    pub law: Revision,
    /// Consistency, modularity, positivity and graph-family assumptions.
    pub premises: Revision,
    /// Verified independent units and complete ascertainment for one draw.
    pub independent_units: Revision,
    /// Eligible target population before assignment.
    pub eligible_population: Revision,
    /// Unselected sampling design with unit frequencies.
    pub unselected_sampling: Revision,
    /// Identity transform with no imputation or fitted preprocessing.
    pub identity_preprocessing: Revision,
    /// Fresh study review binding roster, roles, units, graph and question.
    pub review: Revision,
}

/// The four substantive binary coordinates, graph and reviewed question.
/// No derived identification or sample can be supplied by a caller.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct BinaryStudy {
    plan: StudyPlan,
    graph: CheckedGraph,
    design: CompleteDesign,
    treatment: VariableId,
    outcome: VariableId,
    arm: bool,
    axes: [(VariableId, Use); 4],
}

impl BinaryStudy {
    /// Bind an independent direct-observation design to exactly the declared
    /// treatment, adjustment, feature and outcome axes, in graph order.
    ///
    /// # Errors
    ///
    /// Refuses other profiles, mixed cuts, partial mappings, aliases,
    /// unsupported graph families, domains or unresolved assumptions.
    pub fn new(
        plan: StudyPlan,
        graph: CheckedGraph,
        design: CompleteDesign,
        arm: bool,
    ) -> Result<Self, InvalidFrame> {
        let frame = plan.frame();
        let pins = [
            design.law,
            design.premises,
            design.independent_units,
            design.review,
        ];
        if plan.context().profile.as_str() != BINARY_PROFILE ||
            graph.study() != frame.study ||
            design.eligible_population != frame.population ||
            design.unselected_sampling != frame.sampling ||
            design.identity_preprocessing != frame.preprocessing ||
            pins.iter().any(|pin| pin.scope() != frame.study.scope())
        {
            return Err(InvalidFrame);
        }
        if graph.variables().len() != 4 ||
            !matches!(graph.family(), Family::Dag | Family::Admg)
        {
            return Err(InvalidFrame);
        }
        let axis = |role| {
            let v = plan
                .columns()
                .iter()
                .find(|c| c.role == role)
                .ok_or(InvalidFrame)?
                .variable;
            if v.domain() != Domain::Binary ||
                v.id().tick().is_some() ||
                v.role() != Role::Observed ||
                graph.variable(v.id()) != Some(&v)
            {
                return Err(InvalidFrame);
            }
            Ok((v.id(), role))
        };
        let treatment = axis(Use::Treatment)?;
        let outcome = axis(Use::Outcome)?;
        let mut axes = [
            treatment,
            outcome,
            axis(Use::Adjustment)?,
            axis(Use::Feature)?,
        ];
        axes.sort_unstable_by_key(|&(key, _)| key);
        if !axes
            .iter()
            .map(|(key, _)| *key)
            .eq(graph.variables().iter().map(|v| v.id()))
        {
            return Err(InvalidFrame);
        }
        Ok(Self {
            plan,
            graph,
            design,
            treatment: treatment.0,
            outcome: outcome.0,
            arm,
            axes,
        })
    }

    /// Complete authorized frame including mandatory exclusions.
    pub fn plan(&self) -> &StudyPlan {
        &self.plan
    }

    /// Pinned observational and sampling assumptions.
    pub fn design(&self) -> CompleteDesign {
        self.design
    }

    /// New structural question for this operation.
    pub fn query(&self) -> Query<'_> {
        Query {
            graph: &self.graph,
            law: self.design.law,
            premises: self.design.premises,
            interventions: BTreeMap::from([(
                self.treatment,
                u32::from(self.arm),
            )]),
            outcomes: BTreeSet::from([self.outcome]),
        }
    }

    fn counts(&self, rows: &[Row]) -> Result<[u32; 16], Refused> {
        let mut counts = [0u32; 16];
        for row in rows {
            let Row::Enrolled {
                weight: 1,
                treated,
                adjustment,
                feature,
                preprocessing: 1,
                outcome: Outcome::Measured(y),
                ..
            } = row
            else {
                if matches!(
                    row,
                    Row::Excluded {
                        eligible: false,
                        excluded: true,
                        sampled: false,
                        ..
                    }
                ) {
                    continue;
                }
                return Err(Refused);
            };
            let mut index = 0usize;
            for (_, role) in self.axes {
                let value = match role {
                    Use::Treatment => i64::from(*treated),
                    Use::Adjustment => *adjustment,
                    Use::Feature => *feature,
                    Use::Outcome => *y,
                    _ => return Err(Refused),
                };
                index =
                    index * 2 + usize::try_from(value).map_err(|_| Refused)?;
            }
            let cell = counts.get_mut(index).ok_or(Refused)?;
            *cell = cell.checked_add(1).ok_or(Refused)?;
        }
        if counts.iter().all(|count| *count == 0) {
            return Err(Refused);
        }
        Ok(counts)
    }
}

/// Scientific status after the private host acceptance fence.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Disposition {
    /// Intervention probabilities in outcome order zero then one.
    Distribution([f64; 2]),
    /// An identified functional with inadequate joint sample support.
    IdentifiedWithoutSupport,
    /// Verified nonidentification under the admitted model.
    Obstructed,
}

/// Private structural evidence and numerical disposition, bound to the
/// original reviewed operation. Neither is permission to publish.
pub struct Assessment<'a> {
    study: &'a BinaryStudy,
    proof: Proof<'a>,
    result: Disposition,
}
impl Assessment<'_> {
    /// Full study and original operation.
    pub fn study(&self) -> &BinaryStudy {
        self.study
    }

    /// Scientific disposition for this exact sample.
    pub fn result(&self) -> Disposition {
        self.result
    }

    /// Structural proof for independent replay.
    pub fn proof(&self) -> &Proof<'_> {
        &self.proof
    }
}

/// Re-admit every input and control and run fresh native identification
/// and verification before evaluating one complete binary sample.
///
/// # Errors
///
/// Refuses any lost authorization, incomplete target unit, missing
/// measurement, incompatible design, computational error or lost fence.
pub fn estimate<'a>(
    owner: impl Owner<CohortSite>,
    study: &'a BinaryStudy,
    proposed: &[Site<CohortSite>],
) -> Result<Assessment<'a>, Refused> {
    calculate(owner, study.plan.context(), proposed, |batch| {
        let cohort =
            stage(batch, &study.plan, Some(study)).map_err(|_| Refused)?;
        let counts = study.counts(cohort.rows())?;
        let axes = study.axes.map(|(key, _)| key);
        let sample = Sample {
            revision: study.design.law,
            axes: &axes,
            counts: &counts,
        };
        let query = study.query();
        let proof = identify(&query).map_err(|_| Refused)?;
        let result = match verify(&query, &proof).map_err(|_| Refused)? {
            Verified::Obstruction(_) => Disposition::Obstructed,
            Verified::Functional(functional) => match functional
                .estimate(sample)
            {
                Ok(values) => Disposition::Distribution(
                    values.try_into().map_err(|_| Refused)?,
                ),
                Err(Error::NoSupport) => Disposition::IdentifiedWithoutSupport,
                Err(_) => return Err(Refused),
            },
        };
        Ok(Assessment {
            study,
            proof,
            result,
        })
    })
}
