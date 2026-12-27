use std::collections::BTreeMap;

use crate::{
    Address, Binding, BindingContext, Claim, Error, Key, Kind, Mode, Term,
    TupleRequest, ValidateTuple,
};

/// Validated whole assertion. A comparison reports opposing statements,
/// never logical truth or a release authorization.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Assertion {
    claim: Claim,
    context: BindingContext,
    bindings: Vec<Binding>,
    arguments: Vec<(u32, Option<u32>, Key)>,
}
impl Assertion {
    /// Original terms, provenance and alternatives.
    pub fn claim(&self) -> &Claim {
        &self.claim
    }

    /// Original-order resolution manifest for exact citations and at-cut
    /// selectors.
    pub fn bindings(&self) -> &[Binding] {
        &self.bindings
    }

    /// Compare opposite signs only in one complete context at a common
    /// instant. Compatible but distinct worlds require another explicit
    /// owner operation.
    pub fn opposes_at(&self, other: &Self, time: i64) -> bool {
        let (a, b) = (&self.claim, &other.claim);
        self.context == other.context &&
            a.reference != b.reference &&
            a.predicate == b.predicate &&
            a.environment == b.environment &&
            a.polarity != b.polarity &&
            self.arguments == other.arguments &&
            a.extent.contains(time) &&
            b.extent.contains(time)
    }
}

fn check_terms(claim: &Claim, tenant: &str) -> Result<(), Error> {
    if claim.terms.is_empty() ||
        claim.sources.is_empty() ||
        !matches!(
            (claim.reference.kind(), claim.mode),
            (Kind::Assertion | Kind::State, _) |
                (Kind::Hypothesis, Mode::Hypothesis) |
                (Kind::DerivedKnowledge, Mode::Deduction) |
                (Kind::Observation, Mode::Observation) |
                (Kind::Event | Kind::Relation, Mode::Statement)
        ) ||
        claim.predicate.kind() != Kind::Definition
    {
        return Err(Error::InvalidTuple);
    }
    if claim.terms.len() > 4096 ||
        claim.sources.len() > 4096 ||
        claim.competitors.len() > 4096
    {
        return Err(Error::Budget);
    }
    if [&claim.reference, &claim.environment, &claim.predicate]
        .into_iter()
        .chain(&claim.sources)
        .chain(&claim.competitors)
        .any(|r| r.tenant() != tenant)
    {
        return Err(Error::Scope);
    }
    let mut positions = BTreeMap::new();
    for term in &claim.terms {
        let (name, ordinal) = term.position();
        let next = positions.entry(name).or_insert(0_u32);
        if *next != ordinal {
            return Err(Error::InvalidTuple);
        }
        *next = ordinal.checked_add(1).ok_or(Error::Budget)?;
        match term {
            Term::Address(role)
                if role.address().stable().tenant() != tenant =>
            {
                return Err(Error::Scope);
            },
            Term::Literal(v)
                if v.datatype.tenant() != tenant ||
                    v.unit
                        .as_ref()
                        .is_some_and(|r| r.tenant() != tenant) =>
            {
                return Err(Error::Scope);
            },
            _ => {},
        }
    }
    Ok(())
}

fn matches_target(term: &Term, binding: &Binding) -> bool {
    match (term, &binding.resolved) {
        (Term::Literal(_), None) => true,
        (Term::Address(role), Some(target)) => match role.address() {
            Address::Exact(r) => r == target,
            Address::AtCut(line) => line == target.stable(),
        },
        _ => false,
    }
}

/// Check structural consistency before and after the authoritative GOL call.
/// An unordered role compares canonical terms as a multiset without losing
/// the original order in the evidence record.
///
/// # Errors
/// Rejects foreign or malformed occurrences, failed authorization, unsupported
/// definitions, and partial, inconsistent or substituted owner responses.
pub fn bind(
    claim: Claim,
    context: &BindingContext,
    owner: &impl ValidateTuple,
) -> Result<Assertion, Error> {
    check_terms(&claim, context.tenant.as_str())?;
    let bindings = owner.validate(&TupleRequest {
        context,
        claim: &claim,
    })?;
    if bindings.len() != claim.terms.len() {
        return Err(Error::InvalidTuple);
    }
    let mut names = BTreeMap::new();
    let mut indices = BTreeMap::new();
    let mut arguments = Vec::with_capacity(bindings.len());
    for (term, binding) in claim.terms.iter().zip(&bindings) {
        let (name, ordinal) = term.position();
        let role = (binding.role_index, binding.ordered);
        if !matches_target(term, binding) ||
            names.insert(name, role).is_some_and(|r| r != role) ||
            indices
                .insert(binding.role_index, name)
                .is_some_and(|n| n != name)
        {
            return Err(Error::InvalidTuple);
        }
        arguments.push((
            binding.role_index,
            binding.ordered.then_some(ordinal),
            binding.canonical.clone(),
        ));
    }
    arguments.sort_unstable();
    Ok(Assertion {
        claim,
        context: context.clone(),
        bindings,
        arguments,
    })
}
