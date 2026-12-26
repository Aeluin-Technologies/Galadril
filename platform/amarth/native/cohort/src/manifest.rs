//! An independently established, closed study design.

use amarth_graph::{Domain, Revision, Role, Study, Variable};
use knowledge_contracts::{CohortRole as Use, Context, Purpose};

use crate::InvalidFrame;

/// Approved order. Only the first three controls apply to excluded units.
/// Outcome is absent for masked or censored observations.
pub const ROLES: [Use; 13] = [
    Use::Eligibility,
    Use::Exclusion,
    Use::Sampling,
    Use::Draw,
    Use::Weight,
    Use::Treatment,
    Use::Comparator,
    Use::Adjustment,
    Use::Feature,
    Use::Preprocessing,
    Use::Censoring,
    Use::Missingness,
    Use::Outcome,
];

/// Single study clock and one joint identity draw. All revisions belong
/// to the pre-resolved study manifest, including selectors with no matches.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Frame {
    /// Exact study revision and admitted projection.
    pub study: Study,
    /// Complete population universe.
    pub population: Revision,
    /// Eligibility and exclusion rule.
    pub eligibility: Revision,
    /// Assignment, sampling, censoring and weight design.
    pub sampling: Revision,
    /// Pinned transform and training split.
    pub preprocessing: Revision,
    /// Coherent upstream identity draw and root manifest.
    pub draw: Revision,
    /// Inclusive event time.
    pub start: i64,
    /// Exclusive event time.
    pub end: i64,
    /// Latest permitted availability time.
    pub cutoff: i64,
}

/// One role-specific study slot with an explicit measurement unit.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Column {
    /// Independently authorized use in this contrast.
    pub role: Use,
    /// Study coordinate and domain.
    pub variable: Variable,
    /// Measurement unit and definition revision.
    pub measure: Revision,
}

impl Column {
    fn compatible(self, study: Study) -> bool {
        if self.variable.id().study() != study ||
            self.measure.scope() != study.scope()
        {
            return false;
        }
        let (kind, domain) = (self.variable.role(), self.variable.domain());
        match self.role {
            Use::Eligibility |
            Use::Exclusion |
            Use::Sampling |
            Use::Censoring => {
                kind == Role::Selection && domain == Domain::Binary
            },
            Use::Missingness => kind == Role::Mask && domain == Domain::Binary,
            Use::Weight | Use::Draw => {
                kind == Role::Context && domain == Domain::Count
            },
            Use::Treatment | Use::Comparator => {
                kind == Role::Observed && domain == Domain::Binary
            },
            Use::Outcome |
            Use::Adjustment |
            Use::Feature |
            Use::Preprocessing => {
                matches!(kind, Role::Observed | Role::Proxy) &&
                    !matches!(domain, Domain::Vector(_) | Domain::Real)
            },
        }
    }

    pub(super) fn accepts(self, value: i64) -> bool {
        match self.variable.domain() {
            Domain::Binary => matches!(value, 0 | 1),
            Domain::Count => value >= 0,
            Domain::Finite(levels) | Domain::Ordered(levels) => {
                (0..i64::from(levels)).contains(&value)
            },
            Domain::Real | Domain::Vector(_) => false,
        }
    }
}

/// A study owner's mandatory unit roster and role assignments.
/// Construction verifies shape. Trusted admission separately authenticates
/// the exact frame control and every use, including explicit exclusions.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct StudyPlan {
    context: Box<Context>,
    pub(super) frame: Frame,
    pub(super) members: Vec<Revision>,
    pub(super) columns: Vec<Column>,
}

impl StudyPlan {
    /// Validate the independent roster in ascending stable key order.
    /// This profile supports one column per role and up to 4,096 units.
    ///
    /// # Errors
    ///
    /// Rejects missing or repeated roles, mixed scopes, incompatible variable
    /// definitions, ambiguous membership and invalid study windows.
    pub fn new(
        context: &Context,
        frame: Frame,
        members: Vec<Revision>,
        columns: Vec<Column>,
    ) -> Result<Self, InvalidFrame> {
        let scope = frame.study.scope();
        let pins = [
            frame.population,
            frame.eligibility,
            frame.sampling,
            frame.preprocessing,
            frame.draw,
        ];
        if context.purpose != Purpose::Cohort ||
            frame.start >= frame.end ||
            frame.cutoff < frame.start ||
            pins.iter().any(|r| r.scope() != scope)
        {
            return Err(InvalidFrame);
        }
        if members.is_empty() ||
            members.len() > 4096 ||
            members.iter().any(|r| r.scope() != scope) ||
            members
                .windows(2)
                .any(|p| matches!(p,[a,b] if a.key()>=b.key()))
        {
            return Err(InvalidFrame);
        }
        if !columns.iter().map(|column| column.role).eq(ROLES) {
            return Err(InvalidFrame);
        }
        for column in &columns {
            if !column.compatible(frame.study) ||
                columns.iter().any(|other| {
                    other.variable.id() == column.variable.id() &&
                        (other.variable != column.variable ||
                            other.measure != column.measure)
                })
            {
                return Err(InvalidFrame);
            }
        }
        Ok(Self {
            context: Box::new(context.clone()),
            frame,
            members,
            columns,
        })
    }

    /// Independent operation binding, including projection and cut.
    pub fn context(&self) -> &Context {
        &self.context
    }

    /// Time, design and population commitments.
    pub fn frame(&self) -> Frame {
        self.frame
    }

    /// Mandatory units, including those later excluded.
    pub fn members(&self) -> &[Revision] {
        &self.members
    }

    /// Measurement mapping in approved order.
    pub fn columns(&self) -> &[Column] {
        &self.columns
    }
}

/// One direct scalar occurrence. Host admission authenticates the link
/// from the original owner to this study-local observation reference.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Recorded {
    /// Exact study unit.
    pub member: Revision,
    /// Role, variable, and units.
    pub column: Column,
    /// Occurrence revision in the study manifest.
    pub observation: Revision,
    /// Phenomenon tick.
    pub observed: i64,
    /// First available tick.
    pub available: i64,
}

/// The mandatory frame control and all role-specific admitted uses.
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum CohortSite {
    /// Separate private estimation request with a complete bound study.
    Analysis(Box<crate::BinaryStudy>),
    /// Independently pinned plan. No row may be parsed before checking it.
    Frame(StudyPlan),
    /// Role-specific scalar.
    Input(Recorded),
}
