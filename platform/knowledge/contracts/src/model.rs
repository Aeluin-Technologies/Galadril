use galadril_ontology::connection::Port;

use crate::{Bounds, Flow, Identity, Partition, QualifiedName, SymbolRef};

/// Uniform refusal, without private evidence or decision details.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Refused;

/// Opaque owner-issued identifier. The host must authenticate every binding.
#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub struct Pin(Box<str>);
impl Pin {
    /// Retain exact UTF-8 bytes without collapsing aliases.
    ///
    /// # Errors
    /// Rejects empty names, surrounding space, control characters or more than
    /// 256 bytes.
    pub fn new(raw: &str) -> Result<Self, Refused> {
        if raw.is_empty() ||
            raw.len() > 256 ||
            raw.trim() != raw ||
            raw.chars().any(char::is_control)
        {
            return Err(Refused);
        }
        Ok(Self(raw.into()))
    }

    /// Original spelling.
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// Separate decision domains.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Purpose {
    /// Admitted retrieval operation.
    Ranking,
    /// Closed scientific study population.
    Cohort,
}

/// An observation must be admitted independently for each study use.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum CohortRole {
    /// Membership decision.
    Eligibility,
    /// Exclusion criterion.
    Exclusion,
    /// Reference arm.
    Comparator,
    /// Missingness mechanism.
    Missingness,
    /// Treatment assignment.
    Treatment,
    /// Outcome measurement.
    Outcome,
    /// Adjustment covariate.
    Adjustment,
    /// Sampling design.
    Sampling,
    /// Censoring condition.
    Censoring,
    /// Sample weight.
    Weight,
    /// Transformation input.
    Preprocessing,
    /// Feature measurement.
    Feature,
    /// Joint assignment draw.
    Draw,
}

/// Exact use of one site.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Role {
    /// Eligible ranking result.
    Candidate,
    /// Participating record without candidate authority.
    Record,
    /// Auxiliary source only.
    Evidence,
    /// Restart input.
    Seed,
    /// Channel signal.
    Signal,
    /// Directed incidence.
    Link,
    /// Mandatory selector or computation control.
    Control,
    /// Study-only role.
    Cohort(CohortRole),
}

/// Authenticated principal including the installation and release.
#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub struct Principal {
    /// Verified tenant.
    pub tenant: Pin,
    /// Issuer-qualified actor.
    pub actor: Pin,
    /// Workload and delegation revision.
    pub workload: Pin,
    /// Producer or consumer owner.
    pub owner: Pin,
    /// Installation identity.
    pub installation: Pin,
    /// Exact plugin release and artifact.
    pub plugin: Pin,
    /// Workspace identity.
    pub workspace: Pin,
    /// Ledger identity.
    pub ledger: Pin,
}

/// Canonical request bound to the owner selection partition.
#[derive(Clone, Eq, PartialEq)]
pub struct Context {
    /// Tenant corresponding to the partition commitment.
    pub tenant: Pin,
    /// GOL authenticated tenant and selection snapshot commitments.
    pub partition: Partition,
    /// Single-use operation identifier with versioned semantics.
    pub operation: Pin,
    /// Operation-specific private scope.
    pub scope: Pin,
    /// Admitted recording position.
    pub cut: u64,
    /// Approved operation profile.
    pub profile: Pin,
    /// Authenticated selector, universe, time, model, tape, policy and
    /// request revision.
    pub manifest: Pin,
    /// Approved use.
    pub purpose: Purpose,
    /// Exact private handoff destination.
    pub destination: QualifiedName,
    /// Authenticated requester.
    pub requester: Principal,
    /// Principal executing this computation.
    pub consumer: Principal,
}

/// An exact deployed GOL scalar port.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Endpoint {
    /// Port owner.
    pub principal: Principal,
    /// Source revision, generation, archive, imports, deployment and profile
    /// manifest.
    pub deployment: Pin,
    /// Versioned port identifier.
    pub port: SymbolRef,
    /// Versioned nominal meaning.
    pub meaning: SymbolRef,
    /// Versioned unit and scale.
    pub unit: SymbolRef,
    /// Versioned clock and time semantics.
    pub time: SymbolRef,
    /// Versioned integer representation.
    pub representation: SymbolRef,
    /// Inclusive scalar interval.
    pub bounds: Bounds,
    /// Authenticated port label.
    pub flow: Flow,
}
impl Endpoint {
    pub(crate) fn gol(&self) -> Port {
        Port {
            meaning: self.meaning.clone(),
            unit: self.unit.clone(),
            time: self.time.clone(),
            representation: self.representation.clone(),
            bounds: self.bounds,
            flow: self.flow.clone(),
        }
    }
}

/// One original typed input. P must encode the exact engine-specific site and
/// controls.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Site<P> {
    /// Contiguous zero-based operation slot.
    pub position: u32,
    /// Independent decision role.
    pub role: Role,
    /// Immutable source under its pinned sortal.
    pub source: Identity,
    /// Reserved affected slot or target.
    pub target: Identity,
    /// Original source revision and canonical payload commitment.
    pub publication: Pin,
    /// Immutable affected target revision.
    pub revision: Pin,
    /// Full canonical operation-specific discriminators, including direction
    /// and ordinals.
    pub payload: P,
    /// Actual lossless integer input.
    pub value: i64,
    /// Owner-attested encoded byte cost.
    pub bytes: u64,
    /// Strictly ordered original contributors.
    pub writers: Vec<Principal>,
    /// Strictly ordered affected owners.
    pub owners: Vec<Principal>,
    /// Strictly ordered transitive evidence roots.
    pub roots: Vec<Identity>,
    /// Direct lossless mapping revision with purpose, fields and time scope.
    pub route: Pin,
    /// Exact source port.
    pub producer: Endpoint,
    /// Exact destination port.
    pub consumer: Endpoint,
    /// Complete derivation and control label.
    pub control: Flow,
}

impl std::fmt::Display for Refused {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("selection unavailable")
    }
}
impl std::error::Error for Refused {}
impl std::fmt::Debug for Context {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Context(<private>)")
    }
}
