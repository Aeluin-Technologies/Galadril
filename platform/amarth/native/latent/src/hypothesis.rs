//! Local structural motifs for comparing prespecified mechanisms.
use amarth_graph::{CheckedGraph, Family, Revision, Role, Study, VariableId};

use crate::Error;

/// A query-relative hypothesis with ordered variables `[X,H,Y]`. These motifs
/// need not be mutually exclusive and impose no adjustment rule.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Mechanism {
    /// H is a shared cause of X and Y.
    CommonFactor,
    /// H opens a back-door path for the X to Y contrast.
    Confounder,
    /// H lies on a direct two-edge path from X to Y.
    Mediator,
    /// Baseline H modifies the X response under a declared interaction law.
    Moderator,
    /// X and Y are reflective indicators of H.
    Measurement,
    /// X and Y both affect inclusion H.
    Inclusion,
    /// X is the preceding state of H, which emits Y.
    Dynamic,
    /// Context H changes the X to Y mechanism.
    Regime,
}

/// Required competing account that introduces no additional hidden factor.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Alternative {
    /// Nonlinearity among existing measured predictors.
    MeasuredOnly,
    /// Instrument gain or intercept changes.
    SensorDrift,
    /// Sampling or masking changes.
    SelectionChange,
    /// Dependence between instrument errors.
    CorrelatedErrors,
    /// Longer memory of measured variables.
    AdditionalLag,
}

/// Evidence that could discriminate between competing models.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Discriminator {
    /// Repeat using an independently calibrated instrument.
    IndependentInstrument,
    /// Compare to randomized exposure assignment.
    Randomization,
    /// Measure the intermediate state after exposure and before outcome.
    TimedMediator,
    /// Compare exposure effects within supported baseline strata.
    BaselineStrata,
    /// Verify selection against the eligible population.
    SamplingFrame,
    /// Predict on a prespecified future block.
    FutureBlock,
}

/// Scope of a reviewed measurement search.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Search {
    /// Manifest for a feasible discriminator. Confers no execution authority.
    Proposed(Revision),
    /// Models remain indistinguishable within this manifest of allowed tests.
    Undistinguished(Revision),
}

/// Host-resolved premises under one admitted projection. The host checks
/// manifest kind, graph binding, authority and content before calling.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Evidence {
    /// Study and cut that own all manifests.
    pub study: Study,
    /// Exact graph revision referenced by the supporting manifests.
    pub graph: Revision,
    /// Mechanism law, contrast, timing, support and sampling assumptions.
    pub assumptions: Revision,
    /// Supporting observations and rationale.
    pub support: Revision,
    /// Conflicting observations when present.
    pub conflict: Option<Revision>,
    /// Falsifiable prediction and rejection conditions.
    pub refuter: Revision,
    /// Rival requiring no new factor.
    pub alternative: Alternative,
    /// Discrimination plan or bounded equivalence.
    pub search: Search,
}

impl Evidence {
    fn matches(self, graph: &CheckedGraph) -> bool {
        let (Search::Proposed(plan) | Search::Undistinguished(plan)) =
            self.search;
        self.study == graph.study() &&
            self.graph == graph.revision() &&
            [self.assumptions, self.support, self.refuter, plan]
                .into_iter()
                .chain(self.conflict)
                .all(|item| item.scope() == self.study.scope())
    }
}

/// A checked structural proposal, borrowing its complete source DAG.
#[derive(Debug)]
pub struct Explanation<'a> {
    graph: &'a CheckedGraph,
    variables: [VariableId; 3],
    mechanism: Mechanism,
    evidence: Evidence,
}

impl Explanation<'_> {
    /// Unmodified checked graph and revision.
    pub fn graph(&self) -> &CheckedGraph {
        self.graph
    }

    /// Ordered `[X,H,Y]` occurrence keys.
    pub fn variables(&self) -> [VariableId; 3] {
        self.variables
    }

    /// Validated local role.
    pub fn mechanism(&self) -> Mechanism {
        self.mechanism
    }

    /// Premises including conflict, refutation and the competing model.
    pub fn evidence(&self) -> Evidence {
        self.evidence
    }

    /// Prespecified measurement category when a plan exists.
    pub fn discriminator(&self) -> Option<Discriminator> {
        if matches!(self.evidence.search, Search::Undistinguished(_)) {
            return None;
        }
        Some(match self.mechanism {
            Mechanism::CommonFactor | Mechanism::Measurement => {
                Discriminator::IndependentInstrument
            },
            Mechanism::Confounder => Discriminator::Randomization,
            Mechanism::Mediator => Discriminator::TimedMediator,
            Mechanism::Moderator => Discriminator::BaselineStrata,
            Mechanism::Inclusion => Discriminator::SamplingFrame,
            Mechanism::Dynamic | Mechanism::Regime => {
                Discriminator::FutureBlock
            },
        })
    }
}

fn roles_match([x, h, y]: [Role; 3], mechanism: Mechanism) -> bool {
    let observed = |role| matches!(role, Role::Observed | Role::Proxy);
    match mechanism {
        Mechanism::Measurement => {
            x == Role::Proxy && y == Role::Proxy && h == Role::Hidden
        },
        Mechanism::Dynamic => {
            x == Role::Hidden && h == Role::Hidden && observed(y)
        },
        Mechanism::Regime => observed(x) && h == Role::Context && observed(y),
        Mechanism::Inclusion => {
            observed(x) && h == Role::Selection && observed(y)
        },
        _ => observed(x) && h == Role::Hidden && observed(y),
    }
}

fn motif(
    graph: &CheckedGraph,
    [x, h, y]: [VariableId; 3],
    mechanism: Mechanism,
) -> bool {
    let arrow =
        |a, b| graph.edges().iter().any(|e| e.direction() == Some((a, b)));
    match mechanism {
        Mechanism::CommonFactor |
        Mechanism::Confounder |
        Mechanism::Measurement => arrow(h, x) && arrow(h, y),
        Mechanism::Mediator => arrow(x, h) && arrow(h, y),
        Mechanism::Inclusion => arrow(x, h) && arrow(y, h),
        Mechanism::Moderator => {
            matches!((h.tick(),x.tick()),(Some(before),Some(after)) if before<after) &&
                arrow(x, y) &&
                arrow(h, y)
        },
        Mechanism::Dynamic => {
            x.key() == h.key() &&
                matches!((x.tick(),h.tick()),(Some(before),Some(after)) if before<after) &&
                arrow(x, h) &&
                arrow(h, y)
        },
        Mechanism::Regime => arrow(x, y) && arrow(h, y),
    }
}

/// Check the declared motif against an existing DAG. This checks necessary
/// structural conditions only. An interaction, regime change or measurement
/// law must be justified separately by the cited premises.
/// # Errors
/// Rejects missing or aliased vertices, wrong roles, orientations, chronology,
/// mismatched cuts, foreign premises and unsupported graph families.
pub fn explain(
    graph: &CheckedGraph,
    variables: [VariableId; 3],
    mechanism: Mechanism,
    evidence: Evidence,
) -> Result<Explanation<'_>, Error> {
    let [x, h, y] = variables;
    if graph.family() != Family::Dag ||
        x == h ||
        x == y ||
        h == y ||
        !evidence.matches(graph)
    {
        return Err(Error::InvalidDesign);
    }
    let [Some(a), Some(b), Some(c)] =
        variables.map(|key| graph.variable(key).map(|v| v.role()))
    else {
        return Err(Error::InvalidDesign);
    };
    if !roles_match([a, b, c], mechanism) ||
        !motif(graph, variables, mechanism)
    {
        return Err(Error::InvalidDesign);
    }
    Ok(Explanation {
        graph,
        variables,
        mechanism,
        evidence,
    })
}
