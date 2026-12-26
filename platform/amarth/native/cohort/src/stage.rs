//! Single-pass application of a closed direct-integer contrast.

use std::collections::BTreeMap;

use amarth_graph::{Revision, VariableId};
use knowledge_contracts::{
    Admitted, CohortRole as Use, Context, Purpose, Role, Site,
};

use crate::{CohortSite, Frame, InvalidFrame, Recorded, StudyPlan};

/// Distinguish an unavailable outcome from every substantive value.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Outcome {
    /// Recorded, including a real zero.
    Measured(i64),
    /// Absent under the declared missingness design.
    Missing,
    /// Observation window ended before ascertainment.
    Censored,
    /// Both masks were set.
    CensoredAndMissing,
}

/// Complete case disposition. Exclusion never creates a pseudo-observation.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Row {
    /// Eligibility, exclusion and sampling controls retained independently.
    Excluded {
        /// Pinned unit.
        member: Revision,
        /// Eligible under the frame rules.
        eligible: bool,
        /// Explicitly excluded.
        excluded: bool,
        /// Reached by sampling.
        sampled: bool,
    },
    /// Selected under the declared binary contrast.
    Enrolled {
        /// Pinned unit.
        member: Revision,
        /// Positive frequency weight.
        weight: i64,
        /// The other arm is the independently verified comparator.
        treated: bool,
        /// Prespecified adjustment.
        adjustment: i64,
        /// Recorded study feature.
        feature: i64,
        /// Separate preprocessing input.
        preprocessing: i64,
        /// Observed or explicitly unavailable outcome.
        outcome: Outcome,
    },
}

/// Private result of one operation. This object conveys no rights to
/// estimate, publish or transfer. The host retains its exact input journal.
pub struct StagedCohort {
    plan: StudyPlan,
    rows: Vec<Row>,
}

impl StagedCohort {
    /// Frame used in this private calculation.
    pub fn plan(&self) -> &StudyPlan {
        &self.plan
    }

    /// Entire mandatory population in declared order.
    pub fn rows(&self) -> &[Row] {
        &self.rows
    }

    /// Operation binding for the host's immutable input journal.
    pub fn context(&self) -> &Context {
        self.plan.context()
    }
}

type Input = Site<CohortSite>;

/// A repeated observation must have one stable mapping and value, even
/// when explicitly approved for distinct roles.
#[derive(Eq, PartialEq)]
struct Observation {
    revision: u64,
    member: Revision,
    measure: Revision,
    variable: VariableId,
    observed: i64,
    available: i64,
    value: i64,
}

struct Reader<'a> {
    sites: std::slice::Iter<'a, Input>,
    plan: &'a StudyPlan,
    observations: BTreeMap<u64, Observation>,
    bindings: BTreeMap<VariableId, Revision>,
}

impl Reader<'_> {
    fn take(
        &mut self,
        member: Revision,
        role: Use,
    ) -> Result<i64, InvalidFrame> {
        let site = self.sites.next().ok_or(InvalidFrame)?;
        let CohortSite::Input(record) = &site.payload else {
            return Err(InvalidFrame);
        };
        let expected = self
            .plan
            .columns()
            .iter()
            .find(|column| column.role == role)
            .ok_or(InvalidFrame)?;
        if site.role != Role::Cohort(role) ||
            record.member != member ||
            record.column != *expected ||
            !expected.accepts(site.value)
        {
            return Err(InvalidFrame);
        }
        let observation = resolve(self.plan.frame(), record, site.value)?;
        if self
            .bindings
            .insert(observation.variable, record.observation)
            .is_some_and(|pin| pin != record.observation)
        {
            return Err(InvalidFrame);
        }
        let binding = self.observations.entry(record.observation.key());
        match binding {
            std::collections::btree_map::Entry::Vacant(slot) => {
                slot.insert(observation);
            },
            std::collections::btree_map::Entry::Occupied(slot)
                if slot.get() != &observation =>
            {
                return Err(InvalidFrame);
            },
            _ => (),
        }
        Ok(site.value)
    }

    fn row(&mut self, member: Revision) -> Result<Row, InvalidFrame> {
        self.bindings.clear();
        let eligible = self.take(member, Use::Eligibility)? == 1;
        let excluded = self.take(member, Use::Exclusion)? == 1;
        let sampled = self.take(member, Use::Sampling)? == 1;
        if !eligible || excluded || !sampled {
            return Ok(Row::Excluded {
                member,
                eligible,
                excluded,
                sampled,
            });
        }

        let draw = self.take(member, Use::Draw)?;
        let weight = self.take(member, Use::Weight)?;
        let treated = self.take(member, Use::Treatment)? == 1;
        let comparator = self.take(member, Use::Comparator)? == 1;
        if u64::try_from(draw).ok() !=
            Some(self.plan.frame().draw.generation()) ||
            weight == 0 ||
            treated == comparator
        {
            return Err(InvalidFrame);
        }

        let adjustment = self.take(member, Use::Adjustment)?;
        let feature = self.take(member, Use::Feature)?;
        let preprocessing = self.take(member, Use::Preprocessing)?;
        let censored = self.take(member, Use::Censoring)? == 1;
        let absent = self.take(member, Use::Missingness)? == 1;
        let outcome = match (censored, absent) {
            (true, true) => Outcome::CensoredAndMissing,
            (true, false) => Outcome::Censored,
            (false, true) => Outcome::Missing,
            (false, false) => {
                Outcome::Measured(self.take(member, Use::Outcome)?)
            },
        };
        Ok(Row::Enrolled {
            member,
            weight,
            treated,
            adjustment,
            feature,
            preprocessing,
            outcome,
        })
    }
}

fn resolve(
    frame: Frame,
    record: &Recorded,
    value: i64,
) -> Result<Observation, InvalidFrame> {
    let id = record.column.variable.id();
    if record.observation.scope() != frame.study.scope() ||
        !(frame.start..frame.end).contains(&record.observed) ||
        record.available < record.observed ||
        record.available > frame.cutoff ||
        id.tick().is_some_and(|tick| tick != record.observed)
    {
        return Err(InvalidFrame);
    }
    Ok(Observation {
        revision: record.observation.generation(),
        member: record.member,
        measure: record.column.measure,
        variable: id,
        observed: record.observed,
        available: record.available,
        value,
    })
}

/// Assemble inside the trusted owner's private callback. The expected
/// operation and roster come independently from the authenticated study
/// owner. Neither argument establishes authority. A successful callback
/// still requires the owner's terminal handoff fence.
///
/// # Errors
///
/// Refuses mismatched context, absent controls, role or position changes,
/// inconsistent membership, domain errors and incomplete or surplus input.
/// No partial rows escape a rejected calculation.
pub(super) fn stage(
    batch: &Admitted<'_, CohortSite>,
    plan: &StudyPlan,
    analysis: Option<&crate::BinaryStudy>,
) -> Result<StagedCohort, InvalidFrame> {
    reserve_comparisons(batch, plan, analysis.is_some())?;
    if batch.purpose() != Purpose::Cohort || batch.context() != plan.context()
    {
        return Err(InvalidFrame);
    }
    let (control, sites) = batch.sites().split_first().ok_or(InvalidFrame)?;
    if control.role != Role::Control || control.value != 1 {
        return Err(InvalidFrame);
    }
    match (analysis, &control.payload) {
        (None, CohortSite::Frame(pinned))
            if pinned == plan &&
                plan.context().profile.as_str() !=
                    crate::BINARY_PROFILE => {},
        (Some(query), CohortSite::Analysis(pinned))
            if pinned.as_ref() == query => {},
        _ => return Err(InvalidFrame),
    }
    let mut reader = Reader {
        sites: sites.iter(),
        plan,
        observations: BTreeMap::new(),
        bindings: BTreeMap::new(),
    };
    let mut rows = Vec::with_capacity(plan.members().len());
    for &member in plan.members() {
        rows.push(reader.row(member)?);
    }
    if reader.sites.next().is_some() {
        return Err(InvalidFrame);
    }
    Ok(StagedCohort {
        plan: plan.clone(),
        rows,
    })
}

/// Logical comparison tariff for the bounded direct-integer profile.
/// Charge the full admitted roster before even comparing the frame.
fn reserve_comparisons(
    batch: &Admitted<'_, CohortSite>,
    plan: &StudyPlan,
    estimating: bool,
) -> Result<(), InvalidFrame> {
    const FRAME: u64 = 128;
    const MEMBER: u64 = 32;
    const SCALAR: u64 = 384;

    let limits = batch.limits();
    let members =
        u64::try_from(plan.members().len()).map_err(|_| InvalidFrame)?;
    let sites =
        u64::try_from(batch.sites().len()).map_err(|_| InvalidFrame)?;
    let scalars = sites.checked_sub(1).ok_or(InvalidFrame)?;
    let extra = if estimating {
        if limits.calls == 0 || limits.iterations < 64 {
            return Err(InvalidFrame);
        }
        members
            .checked_mul(32)
            .and_then(|n| n.checked_add(65536))
            .ok_or(InvalidFrame)?
    } else {
        0
    };
    let required = members
        .checked_mul(MEMBER)
        .and_then(|cost| cost.checked_add(FRAME))
        .and_then(|cost| cost.checked_add(extra))
        .and_then(|cost| cost.checked_add(scalars.checked_mul(SCALAR)?))
        .ok_or(InvalidFrame)?;
    if required > limits.comparisons ||
        members > limits.selected ||
        limits.draws == 0
    {
        return Err(InvalidFrame);
    }
    Ok(())
}
