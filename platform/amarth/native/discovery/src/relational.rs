//! Exact ground-MAG oracle for synthetic, one-hop bipartite studies.
//!
//! The grounding supplies traversable relationships only. Its role direction
//! is never used as a causal label. A CI answer concerns an observed pair,
//! independent of how many paths or perspectives expose that pair.
use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{Edge, Grounding, Mark, Revision, Role, VariableId as Id};

use crate::search::{Session, pair, pairs};
use crate::{Cost, Decision, Error, Evidence, Query, Request, Stop, subsets};

mod classes;

/// Host-attested design and work ceilings in addition to the request budget.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Design {
    /// Known complete relationship roster, including authorized isolates.
    pub complete_skeleton: Option<bool>,
    /// No hidden variable descends from another hidden variable.
    pub no_latent_descendants: Option<bool>,
    /// Exact synthetic CI only. No empirical network estimates.
    pub synthetic_oracle: Option<bool>,
    /// Ordered path manifestations, including reversals and deleted pairs.
    pub max_paths: usize,
    /// Three choices per surviving pair, counted across all proposals.
    pub max_assignments: usize,
    /// Total separation comparisons across every accepted MAG proposal.
    pub max_lookups: usize,
}

/// A bridge-burning traversal relative to a particular starting occurrence.
#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub struct Path {
    /// Perspective at the source of this traversal.
    pub origin: Id,
    /// Whether the starting role is the relationship terminal.
    pub from_terminal: bool,
    /// First relationship occurrence.
    pub first: Revision,
    /// Optional intermediate attribute and second relationship.
    pub extension: Option<(Id, Revision)>,
    /// Terminal attribute in this perspective.
    pub end: Id,
    /// Origin and end marks, absent only on a witnessed separation.
    pub marks: Option<(Mark, Mark)>,
}

/// Private synthetic result. No checked unrestricted PAG or schema-wide claim.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Projection {
    /// Pinned execution and study assumptions.
    pub request: Request,
    /// Admitted synthetic design and ceilings.
    pub design: Design,
    /// Original schema and dependency binding.
    pub rule: amarth_graph::RelationalRule,
    /// Grounding revision, including dependency and schema.
    pub grounding: Revision,
    /// Input relationship skeleton.
    pub skeleton: Revision,
    /// Ordered observed universe with isolates.
    pub variables: Vec<amarth_graph::Variable>,
    /// Distinct invariant pairs. A varying endpoint is a circle.
    pub edges: Vec<Edge>,
    /// Every ordered manifestation with its supporting occurrences.
    pub paths: Vec<Path>,
    /// All conditioning queries, including every separating witness.
    pub tests: BTreeMap<Query, Decision>,
    /// CI calls and total checkpoints.
    pub cost: Cost,
    /// Total attempted assignments, including invalid ones.
    pub assignments: usize,
    /// Total comparisons against the observed CI table.
    pub lookups: usize,
    /// Number of compatible no-selection maximal ancestral graphs.
    pub compatible: usize,
}

fn validate(r: &Request, g: &Grounding, d: Design) -> Result<Vec<Id>, Error> {
    let p = r.premises;
    if [
        p.markov,
        p.faithful,
        p.acyclic,
        p.selection_free,
        p.valid_ci,
        d.complete_skeleton,
        d.no_latent_descendants,
        d.synthetic_oracle,
    ]
    .iter()
    .any(|v| *v != Some(true))
    {
        return Err(Error::Incompatible);
    }
    if r.variables.len() > 4 ||
        r.variables.len() < 2 ||
        r.study != g.graph().study() ||
        r.protocol.scope() != r.study.scope() ||
        r.output.scope() != r.study.scope()
    {
        return Err(Error::Incompatible);
    }
    let mut vars = r.variables.clone();
    vars.sort_unstable();
    if vars != g.graph().variables() ||
        vars.iter().any(|v| v.role() != Role::Observed)
    {
        return Err(Error::Incompatible);
    }
    Ok(vars.iter().map(|v| v.id()).collect())
}

fn paths(
    s: &mut Session<'_>,
    g: &Grounding,
    d: Design,
) -> Result<Vec<Path>, Error> {
    let mut neighbors = BTreeMap::<Id, Vec<(Id, Revision, bool)>>::new();
    for edge in g.graph().edges() {
        s.step()?;
        let (x, y) = edge.direction().ok_or(Error::Incompatible)?;
        let link = g.support(x, y).ok_or(Error::Incompatible)?;
        neighbors.entry(x).or_default().push((y, link, true));
        neighbors.entry(y).or_default().push((x, link, false));
    }
    let mut paths = BTreeSet::new();
    let mut record = |path: Path| {
        s.step()?;
        if paths.len() >= d.max_paths {
            return Err(Error::Incomplete(s.cost));
        }
        if !paths.insert(path) {
            return Err(Error::Conflict);
        }
        Ok(())
    };
    for (&origin, links) in &neighbors {
        for &(mid, first, from_terminal) in links {
            let direct = Path {
                origin,
                from_terminal,
                first,
                extension: None,
                end: mid,
                marks: None,
            };
            record(direct.clone())?;
            for &(end, second, _) in
                neighbors.get(&mid).ok_or(Error::Incompatible)?
            {
                if end != origin && second != first {
                    record(Path {
                        extension: Some((mid, second)),
                        end,
                        ..direct
                    })?;
                }
            }
        }
    }
    Ok(paths.into_iter().collect())
}

/// Compute exact CI equivalence on two to four observed coordinates, then
/// project one canonical result into every one- and two-hop perspective.
/// The evidence session must authenticate the complete protocol including
/// the supplied grounding, design, budgets and source revision at each check.
/// # Errors
/// Rejects unsupported designs, missing paths, conflicting CI, cancellation
/// and any exhausted bound. Partial enumeration cannot yield marks.
pub fn project(
    r: &Request,
    g: &Grounding,
    d: Design,
    oracle: &mut dyn GroundOracle,
) -> Result<Projection, Error> {
    let mut bound = Bound { oracle, g, d };
    bound.check(r).map_err(Error::Stopped)?;
    let ids = validate(r, g, d)?;
    let mut s = Session {
        request: r,
        evidence: &mut bound,
        cost: Cost::default(),
        tests: BTreeMap::new(),
    };
    let mut paths = paths(&mut s, g, d)?;
    let mut surviving: BTreeSet<_> = pairs(&ids).collect();
    for depth in 0..=ids.len() - 2 {
        if depth > r.budget.depth {
            return Err(Error::Incomplete(s.cost));
        }
        for (x, y) in pairs(&ids) {
            let pool: Vec<_> =
                ids.iter().copied().filter(|&v| v != x && v != y).collect();
            subsets::visit(&pool, depth, &mut Vec::new(), &mut |given| {
                if s.test((x, y), given)? {
                    surviving.remove(&(x, y));
                }
                Ok(())
            })?;
        }
    }
    let supported = paths.iter().map(|v| pair(v.origin, v.end)).collect();
    if !surviving.is_subset(&supported) {
        return Err(Error::Incompatible);
    }
    let result = classes::reconstruct(&mut s, &surviving, d)?;
    for path in &mut paths {
        s.step()?;
        path.marks =
            result
                .marks
                .get(&pair(path.origin, path.end))
                .map(|&(a, b)| {
                    if path.origin < path.end {
                        (a, b)
                    } else {
                        (b, a)
                    }
                });
    }
    let edges = result
        .marks
        .into_iter()
        .map(|((a, b), (x, y))| {
            Edge::new(a, x, b, y, r.protocol).map_err(|_| Error::Conflict)
        })
        .collect::<Result<_, _>>()?;
    s.evidence.check(r).map_err(Error::Stopped)?;
    Ok(Projection {
        request: r.clone(),
        design: d,
        rule: g.rule(),
        grounding: g.graph().revision(),
        skeleton: g.skeleton(),
        variables: g.graph().variables().to_vec(),
        edges,
        paths,
        tests: s.tests,
        cost: s.cost,
        assignments: result.assignments,
        lookups: result.lookups,
        compatible: result.compatible,
    })
}

/// Live admission for the relational projection in addition to the CI study.
pub trait GroundOracle: Evidence {
    /// Check the exact role grounding and synthetic design on this invocation.
    /// # Errors
    /// Deny missing or revoked authority and changed inputs.
    fn check_grounding(
        &self,
        grounding: &Grounding,
        design: Design,
    ) -> Result<(), Stop>;
}

struct Bound<'a> {
    oracle: &'a mut dyn GroundOracle,
    g: &'a Grounding,
    d: Design,
}
impl Evidence for Bound<'_> {
    fn check(&self, r: &Request) -> Result<(), Stop> {
        self.oracle.check(r)?;
        self.oracle.check_grounding(self.g, self.d)
    }

    fn test(&mut self, query: &Query) -> Result<Decision, Stop> {
        self.oracle.test(query)
    }
}
