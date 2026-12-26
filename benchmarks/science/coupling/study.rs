//! Test-only synthetic study owner and complete direct binary roster.

use amarth_cohort::{
    BINARY_PROFILE, BinaryStudy, CohortSite, Column, CompleteDesign,
    Disposition, Frame, ROLES, Recorded, StudyPlan, estimate,
};
use amarth_graph::{
    CandidateGraph, Domain, Edge, Family, Limits, Revision, Role as Kind,
    Scope, Study, Variable, VariableId,
};
use knowledge_contract_fixtures::{context, owner, site};
use knowledge_contracts::{CohortRole as Use, Pin, Purpose, Role, Site};

use crate::Test;
use crate::tape::{Matching, Run};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Challenge {
    None,
    Bow,
    ChangeArm,
    ChangePopulation,
    NoSupport,
    Revoke,
    WithdrawExclusion,
    Feedback,
    Stale,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct Scenario {
    swap: bool,
}
impl Scenario {
    pub fn swapped() -> Self {
        Self { swap: true }
    }
}

/// Semantic target independent of graph, linkage and review revisions.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Target {
    population: u64,
    treatment: u64,
    arm: bool,
    outcome: u64,
    measurement: u64,
    ticks: (i64, i64),
}
impl Target {
    pub fn required() -> Self {
        Self {
            population: 3,
            treatment: 1,
            arm: true,
            outcome: 4,
            measurement: 104,
            ticks: (1, 3),
        }
    }
}

/// Root identifiers refer to physical contributions. Aliases never create new
/// roots.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Binding {
    pub revision: u64,
    pub matching: Matching,
    pub scenario: Scenario,
    pub x: u32,
    pub y: u32,
    pub target: Target,
    pub challenge: Challenge,
}

impl Binding {
    pub fn new(
        run: &Run,
        matching: Matching,
        scenario: Scenario,
        challenge: Challenge,
    ) -> Test<Self> {
        let mut target = Target::required();
        let x = match (run.revision, run.root) {
            (1, "X1") => 1001,
            (2, "X2") => 1002,
            _ => return Err("unknown input cut".into()),
        };
        let mut y = 2001 + u32::from(scenario.swap);
        match challenge {
            Challenge::Feedback => y = x,
            Challenge::ChangeArm => target.arm = false,
            Challenge::ChangePopulation => target.population = 33,
            _ => (),
        }
        Ok(Self {
            revision: run.revision,
            matching,
            scenario,
            x,
            y,
            target,
            challenge,
        })
    }

    fn generation(self) -> u64 {
        let variant = match self.challenge {
            Challenge::Bow => 1,
            Challenge::ChangeArm => 2,
            Challenge::ChangePopulation => 3,
            Challenge::NoSupport => 4,
            _ => 0,
        };
        1000 * self.revision +
            100 * u64::from(self.scenario.swap) +
            10 * variant +
            1 +
            u64::from(!self.matching.first())
    }

    fn study(self) -> Test<BinaryStudy> {
        if self.x == self.y {
            return Err("overlapping likelihood roots".into());
        }
        let generation = self.generation();
        let scope = Scope::new(1, 2, 3, 4)?;
        let pin = |key| Revision::new(scope, key, generation);
        let stable = |key| Revision::new(scope, key, 1);
        let study = Study::new(pin(1)?, pin(2)?)?;
        let mut ctx = context(
            Purpose::Cohort,
            "1",
            "2",
            BINARY_PROFILE,
            &format!("review-{generation}"),
            self.revision,
        )?;
        ctx.manifest = Pin::new(&format!(
            "X{}-Y{}-{}-{generation}",
            self.x,
            self.y,
            self.matching.labels()
        ))?;
        let frame = Frame {
            study,
            population: stable(self.target.population)?,
            eligibility: stable(5)?,
            sampling: stable(6)?,
            preprocessing: stable(7)?,
            draw: pin(8)?,
            start: self.target.ticks.0,
            end: self.target.ticks.1,
            cutoff: 3,
        };
        let members = (400..419).map(stable).collect::<Result<Vec<_>, _>>()?;
        let columns = ROLES
            .into_iter()
            .zip(10..)
            .map(|(role, next)| column(study, role, next, self.target))
            .collect::<Test<Vec<_>>>()?;
        let mut axes = columns
            .iter()
            .filter(|c| c.variable.id().key() <= 4)
            .map(|c| c.variable)
            .collect::<Vec<_>>();
        axes.sort_unstable();
        let plan = StudyPlan::new(&ctx, frame, members, columns)?;
        let bow = self.challenge == Challenge::Bow;
        let premises = pin(if bow { 32 } else { 31 })?;
        let mut edges = Vec::new();
        for a in &axes {
            for b in &axes {
                if a.id() < b.id() {
                    edges.push(Edge::directed(a.id(), b.id(), premises)?)
                }
            }
        }
        if bow {
            edges.push(Edge::bidirected(
                VariableId::new(study, self.target.treatment)?,
                VariableId::new(study, self.target.outcome)?,
                premises,
            )?)
        }
        let family = if bow { Family::Admg } else { Family::Dag };
        let graph = CandidateGraph::new(
            study,
            pin(30)?,
            family,
            axes,
            edges,
            Limits::default(),
        )?
        .validate()?;
        let design = CompleteDesign {
            law: pin(33)?,
            premises,
            independent_units: pin(34)?,
            eligible_population: frame.population,
            unselected_sampling: frame.sampling,
            identity_preprocessing: frame.preprocessing,
            review: pin(35)?,
        };
        Ok(BinaryStudy::new(plan, graph, design, self.target.arm)?)
    }

    fn value(self, i: i64, role: Use) -> Test<i64> {
        let outside = i == 18;
        let value = match role {
            Use::Eligibility | Use::Sampling => i64::from(!outside),
            Use::Exclusion => i64::from(outside),
            Use::Treatment => i & 1,
            Use::Comparator => 1 - (i & 1),
            Use::Adjustment => (i >> 1) & 1,
            Use::Feature => (i >> 2) & 1,
            Use::Outcome
                if self.challenge == Challenge::NoSupport && i == 15 =>
            {
                0
            },
            Use::Outcome if i < 16 => (i >> 3) & 1,
            Use::Outcome => i64::from(
                (i == 17) ^ (!self.matching.first()) ^ self.scenario.swap,
            ),
            Use::Censoring | Use::Missingness => 0,
            Use::Draw => i64::try_from(self.generation())?,
            Use::Weight | Use::Preprocessing => 1,
        };
        Ok(value)
    }

    fn roster(self, analysis: &BinaryStudy) -> Test<Vec<Site<CohortSite>>> {
        let mut inputs = vec![site(
            0,
            Role::Control,
            1,
            CohortSite::Analysis(Box::new(analysis.clone())),
        )?];
        for (i, &member) in (0i64..).zip(analysis.plan().members()) {
            for &column in analysis.plan().columns() {
                let role = column.role;
                if i == 18 &&
                    !matches!(
                        role,
                        Use::Eligibility | Use::Exclusion | Use::Sampling
                    )
                {
                    continue;
                }
                let position = u32::try_from(inputs.len())?;
                let observed = if role == Use::Outcome { 2 } else { 1 };
                let payload = CohortSite::Input(Recorded {
                    column,
                    member,
                    observation: Revision::new(
                        member.scope(),
                        500 + u64::from(position),
                        self.generation(),
                    )?,
                    observed,
                    available: observed,
                });
                inputs.push(site(
                    position,
                    Role::Cohort(role),
                    self.value(i, role)?,
                    payload,
                )?);
            }
        }
        for item in &mut inputs {
            for root in [self.x, self.y] {
                item.roots.push(site(root, Role::Control, 1, ())?.source);
            }
            item.roots.sort();
        }
        Ok(inputs)
    }

    pub fn evaluate(self) -> Test<Disposition> {
        let analysis = self.study()?;
        let expected = self.roster(&analysis)?;
        let mut proposal = self.roster(&analysis)?;
        if self.challenge == Challenge::WithdrawExclusion {
            proposal.retain(|s| {
                s.role != Role::Cohort(Use::Exclusion) || s.value != 1
            });
        }
        if self.challenge == Challenge::Stale {
            let stale = Self {
                revision: 3 - self.revision,
                x: 2003 - self.x,
                ..self
            };
            proposal = stale.roster(&stale.study()?)?;
        }
        let guard = owner(analysis.plan().context(), &expected, false);
        Ok(estimate(guard, &analysis, &proposal)?.result())
    }
}

fn column(study: Study, role: Use, next: u64, target: Target) -> Test<Column> {
    let (key, domain, kind) = match role {
        Use::Treatment => (target.treatment, Domain::Binary, Kind::Observed),
        Use::Adjustment => (2, Domain::Binary, Kind::Observed),
        Use::Feature => (3, Domain::Binary, Kind::Observed),
        Use::Outcome => (target.outcome, Domain::Binary, Kind::Observed),
        Use::Comparator => (next, Domain::Binary, Kind::Observed),
        Use::Preprocessing => (next, Domain::Count, Kind::Observed),
        Use::Draw | Use::Weight => (next, Domain::Count, Kind::Context),
        Use::Missingness => (next, Domain::Binary, Kind::Mask),
        Use::Eligibility | Use::Sampling | Use::Exclusion | Use::Censoring => {
            (next, Domain::Binary, Kind::Selection)
        },
    };
    let measure = if role == Use::Outcome {
        target.measurement
    } else {
        100 + key
    };
    Ok(Column {
        role,
        variable: Variable::new(VariableId::new(study, key)?, domain, kind)?,
        measure: Revision::new(study.scope(), measure, 1)?,
    })
}
