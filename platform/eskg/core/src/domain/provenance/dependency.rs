use crate::{Error, Kind, Ref};

/// Meaning of one input occurrence in a frozen proof instance. Role and
/// original vector position survive even if the same pin is used repeatedly.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DependencyRole {
    /// Originating capture or publication.
    Source,
    /// Exact reading used as positive structural support.
    Observation,
    /// Prior claim or derived result used as structural support.
    Premise,
    /// Deployed rule definition.
    Rule,
    /// Deployed model definition, including the owner's artifact manifest.
    Model,
    /// Responsible party for the activity.
    Agent,
    /// Evidence against a proposition.
    Contest,
    /// An alternative considered by the producer.
    Competitor,
    /// Completed read domain, including empty selections.
    Selection,
    /// Completed lower-stratum read. The rule owner validates closure.
    NegativeRead,
    /// Additional influence such as configuration, policy or a tie break.
    Control,
}

impl DependencyRole {
    fn accepts(self, kind: Kind) -> bool {
        match self {
            Self::Source => kind == Kind::Source,
            Self::Observation => kind == Kind::Observation,
            Self::Premise | Self::Competitor => proposition(kind),
            Self::Rule | Self::Model => kind == Kind::Definition,
            Self::Agent => kind == Kind::Agent,
            Self::Contest => {
                proposition(kind) ||
                    matches!(kind, Kind::Observation | Kind::Evidence)
            },
            Self::Selection | Self::NegativeRead => kind == Kind::Selector,
            Self::Control => true,
        }
    }

    pub(super) fn requires_support(self) -> bool {
        matches!(self, Self::Observation | Self::Premise)
    }
}

fn proposition(kind: Kind) -> bool {
    matches!(
        kind,
        Kind::Assertion |
            Kind::DerivedKnowledge |
            Kind::Hypothesis |
            Kind::Relation |
            Kind::State |
            Kind::Projection
    )
}

pub(super) fn needs_proof(kind: Kind) -> bool {
    kind == Kind::Observation || proposition(kind)
}

/// One typed immutable input. No current-head resolution occurs during a walk.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Dependency {
    role: DependencyRole,
    reference: Ref,
}

impl Dependency {
    /// Bind an occurrence to an exact issuer and revision.
    ///
    /// # Errors
    /// Returns an invalid tuple error for incompatible structural kinds.
    pub fn new(role: DependencyRole, reference: Ref) -> Result<Self, Error> {
        if !role.accepts(reference.kind()) {
            return Err(Error::InvalidTuple);
        }
        Ok(Self { role, reference })
    }

    /// Meaning assigned by the proof producer.
    pub fn role(&self) -> DependencyRole {
        self.role
    }

    /// Original immutable input.
    pub fn reference(&self) -> &Ref {
        &self.reference
    }
}

/// One conjunctive explanation. Distinct evidence identities for the same
/// output remain alternatives. This record never promotes a claim to truth.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Justification {
    id: Ref,
    output: Ref,
    activity: Ref,
    inputs: Vec<Dependency>,
}

impl Justification {
    /// Construct a structural proof occurrence. The host authenticates the
    /// manifest, including actual roles, agents and all control dependencies.
    ///
    /// # Errors
    /// Rejects foreign pins, malformed roles, oversized occurrences,
    /// acquisitions without a source and derived knowledge without a rule
    /// or model.
    pub fn new(
        id: Ref,
        output: Ref,
        activity: Ref,
        inputs: Vec<Dependency>,
    ) -> Result<Self, Error> {
        if inputs.len() > 4096 {
            return Err(Error::Budget);
        }
        if id.kind() != Kind::Evidence ||
            !needs_proof(output.kind()) ||
            !matches!(activity.kind(), Kind::Activity | Kind::Run)
        {
            return Err(Error::InvalidTuple);
        }
        let proof = Self {
            id,
            output,
            activity,
            inputs,
        };
        if proof.pins().any(|r| r.tenant() != proof.output.tenant()) {
            return Err(Error::Scope);
        }
        proof.check_support()?;
        Ok(proof)
    }

    fn check_support(&self) -> Result<(), Error> {
        use DependencyRole as D;
        let has = |role| self.inputs.iter().any(|input| input.role == role);
        let acquired = self.output.kind() == Kind::Observation;
        let supported = self
            .inputs
            .iter()
            .any(|input| input.role.requires_support());
        if (acquired && (!has(D::Source) || supported)) ||
            (!acquired && !supported) ||
            (self.output.kind() == Kind::DerivedKnowledge &&
                !has(D::Rule) &&
                !has(D::Model))
        {
            return Err(Error::InvalidLineage);
        }
        Ok(())
    }

    /// Exact evidence manifest identifying this occurrence.
    pub fn id(&self) -> &Ref {
        &self.id
    }

    /// Exact revision being explained.
    pub fn output(&self) -> &Ref {
        &self.output
    }

    /// Acquisition or transformation.
    pub fn activity(&self) -> &Ref {
        &self.activity
    }

    /// Original occurrence order with multiplicities intact.
    pub fn inputs(&self) -> &[Dependency] {
        &self.inputs
    }

    pub(super) fn pins(&self) -> impl Iterator<Item = &Ref> {
        [&self.id, &self.activity]
            .into_iter()
            .chain(self.inputs.iter().map(Dependency::reference))
    }
}
