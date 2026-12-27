use crate::{Error, History, Key, Ref, Snapshot, TimeFilter};

/// Poll before each bounded unit and before handing off staged outputs.
pub trait Cancellation {
    /// True once the caller has withdrawn the request.
    fn cancelled(&self) -> bool;
}

/// Dependency semantics for change propagation.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum InfluenceKind {
    /// Grounded premise.
    Logical,
    /// Factor or solver input.
    Probabilistic,
    /// Identification or causal model input.
    Causal,
    /// Ranking or graph contributor.
    Associative,
    /// Production ancestry.
    Provenance,
    /// Execution prerequisite.
    Execution,
}

/// Directed dependency from an input to a consumer. Only logical groups are
/// alternatives.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Influence {
    /// Exact contributor.
    pub input: Ref,
    /// Result affected by changes.
    pub consumer: Ref,
    /// Dependency semantics.
    pub kind: InfluenceKind,
    /// Typed operation site.
    pub site: u32,
    /// Justification or contributor set.
    pub group: u32,
    /// Position within this group.
    pub occurrence: u32,
}

/// Host-authenticated partition request. Scope also binds purpose,
/// destination, workload and mandatory input universe.
#[derive(Clone, Debug)]
pub struct Admission {
    /// Verified tenant namespace.
    pub tenant: Key,
    /// Private host binding.
    pub scope: Key,
    /// Approved profile.
    pub profile: Key,
    /// Closed recording position.
    pub cut: u64,
    /// Admitted generation number.
    pub frontier: u64,
    /// Optional phenomenon filter. Absence admits all times.
    pub filter: Option<TimeFilter>,
    /// Verified selector revisions including negative membership.
    pub selectors: Vec<Ref>,
    /// Bound on visible records.
    pub limit: usize,
}

/// Live host decisions, never cached in the history. Missing mandatory data
/// or unknown authorization must be an error, never a partial answer.
pub trait AdmitCut {
    /// Validate current authority, universe completeness, profile and pins.
    /// Called before access and again before returning internal work.
    ///
    /// # Errors
    /// Refuse incomplete, revoked or unsupported requests.
    fn check(&self, request: &Admission) -> Result<(), Error>;
    /// Validate all obligations of this exact revision, including controls.
    /// False is allowed only for a denied member of an expressly restricted
    /// projection.
    ///
    /// # Errors
    /// Refuse unavailable evidence or indeterminate access.
    fn includes(
        &self,
        request: &Admission,
        revision: &Ref,
    ) -> Result<bool, Error>;
}

/// Trusted reference scan. The host must isolate the authorization scan's
/// work from visible quotas and provide a separate atomic release fence.
///
/// # Errors
/// Fails closed on incomplete cuts, authority failure, cancellation or
/// overflow.
pub fn admit(
    history: &History,
    request: Admission,
    host: &impl AdmitCut,
    cancel: &impl Cancellation,
) -> Result<Snapshot, Error> {
    host.check(&request)?;
    if history.tenant() != request.tenant.as_str() {
        return Err(Error::Scope);
    }
    if request.cut > history.cut() {
        return Err(Error::Unavailable);
    }
    let mut records = Vec::new();
    for line in history.lines() {
        if cancel.cancelled() {
            return Err(Error::Cancelled);
        }
        let Some(head) = history.head(line, request.cut)? else {
            continue;
        };
        let Some(extent) = head.edit().extent() else {
            continue;
        };
        let reference = head.edit().reference();
        if !host.includes(&request, reference)? {
            continue;
        }
        if cancel.cancelled() {
            return Err(Error::Cancelled);
        }
        if request.filter.is_some_and(|filter| !filter.matches(extent)) {
            continue;
        }
        if records.len() >= request.limit {
            return Err(Error::Budget);
        }
        records.push(crate::Record {
            reference: reference.clone(),
            extent,
        });
    }
    if cancel.cancelled() {
        return Err(Error::Cancelled);
    }
    host.check(&request)?;
    Snapshot::new(
        history.tenant(),
        request.scope,
        request.profile,
        request.cut,
        request.frontier,
        records,
        request.selectors,
    )
}

/// Live binding request supplied by the host.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct BindingContext {
    /// Verified tenant namespace.
    pub tenant: Key,
    /// Operation, authorization and dependency manifest handle.
    pub scope: Key,
    /// Closed recording position for stable references.
    pub cut: u64,
    /// Separately trusted minimum profile.
    pub minimum_profile: Key,
}

/// Whole-tuple validation request.
pub struct TupleRequest<'a> {
    /// Verified context.
    pub context: &'a BindingContext,
    /// Original proposal, including provenance and all competitors.
    pub claim: &'a crate::Claim,
}

/// Sole semantic authority for role and literal validation.
pub trait ValidateTuple {
    /// Resolve the exact deployed predicate manifest and validate its profile,
    /// import closure, evidence, approval and capabilities. Check all terms,
    /// direction, multiplicities, aliases, units and provenance under present
    /// rights. Resolve at-cut addresses against the complete cut, preserving
    /// historical references only where the declaration permits them. Return
    /// one canonical binding per argument in original order.
    ///
    /// # Errors
    /// Refuse unknown or stale pins, incomplete inputs, semantic or access
    /// failures.
    fn validate(
        &self,
        request: &TupleRequest<'_>,
    ) -> Result<Vec<crate::Binding>, Error>;
}
