/// Internal diagnostics. The host must redact private causes at release.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Error {
    /// Empty, oversized or noncanonical identifier.
    InvalidKey,
    /// Wrong tenant or partition.
    Scope,
    /// Malformed extent or selector.
    InvalidTime,
    /// Revision reuse or failed predecessor comparison.
    Conflict,
    /// Incomplete cut or unavailable evidence.
    Unavailable,
    /// Malformed incidence or invalid binding.
    InvalidTuple,
    /// Incomplete split or invalid ancestry.
    InvalidLineage,
    /// Live admission refused.
    Denied,
    /// Bound exceeded.
    Budget,
    /// Caller cancelled the operation.
    Cancelled,
}

/// Structural identity independent of business classification.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Kind {
    /// Catalog referent.
    Entity,
    /// Acquisition occurrence.
    Observation,
    /// Reified proposition.
    Assertion,
    /// Source passage.
    Passage,
    /// Indexed concept.
    Concept,
    /// Occurrence in the world.
    Event,
    /// Time-dependent property.
    State,
    /// Membership subscription.
    Selector,
    /// Computation record.
    Run,
    /// Derived view.
    Projection,
    /// Revisable explanation.
    Hypothesis,
    /// External evidence manifest.
    Evidence,
    /// Approved definition binding.
    Definition,
    /// Recorded choice.
    Decision,
    /// Instrument reading.
    Measurement,
    /// One n-ary incidence with an independently bound definition.
    Relation,
    /// Origin of a reported observation, independent of the reporter.
    Source,
    /// A specific transformation or collection activity.
    Activity,
    /// Actor responsible for an activity.
    Agent,
    /// Proposition with independently verified reasoning and support.
    DerivedKnowledge,
    /// Immutable account of a change to an earlier state.
    Revision,
}

/// Opaque identifier. The compact profile admits up to 256 UTF-8 bytes.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Key(Box<str>);
impl Key {
    /// Validate without normalizing or otherwise conflating distinct names.
    ///
    /// # Errors
    /// Rejects empty names, surrounding space, control characters and
    /// oversized keys.
    pub fn new(raw: &str) -> Result<Self, Error> {
        if raw.is_empty() ||
            raw.len() > 256 ||
            raw.trim() != raw ||
            raw.chars().any(char::is_control)
        {
            return Err(Error::InvalidKey);
        }
        Ok(Self(raw.into()))
    }

    /// Original identifier.
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// A non-recyclable line. The host binds issuer injectively to installation,
/// owner, workspace and collection.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Stable {
    tenant: Key,
    issuer: Key,
    kind: Kind,
    key: Key,
}

impl Stable {
    /// Construct an object address.
    ///
    /// # Errors
    /// Returns an invalid identifier error for malformed components.
    pub fn new(
        tenant: &str,
        issuer: &str,
        kind: Kind,
        key: &str,
    ) -> Result<Self, Error> {
        Ok(Self {
            tenant: Key::new(tenant)?,
            issuer: Key::new(issuer)?,
            kind,
            key: Key::new(key)?,
        })
    }

    /// Opaque tenant identifier.
    pub fn tenant(&self) -> &str {
        self.tenant.as_str()
    }

    /// Opaque issuer identifier.
    pub fn issuer(&self) -> &str {
        self.issuer.as_str()
    }

    /// Opaque key identifier.
    pub fn key(&self) -> &str {
        self.key.as_str()
    }

    /// Structural classification.
    pub fn kind(&self) -> Kind {
        self.kind
    }
}

/// An immutable occurrence. Lexical order never denotes chronology.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Ref {
    stable: Stable,
    revision: Key,
}
impl Ref {
    /// Construct an exact address.
    ///
    /// # Errors
    /// Rejects malformed components.
    pub fn new(
        tenant: &str,
        issuer: &str,
        kind: Kind,
        key: &str,
        revision: &str,
    ) -> Result<Self, Error> {
        Ok(Self {
            stable: Stable::new(tenant, issuer, kind, key)?,
            revision: Key::new(revision)?,
        })
    }

    /// Opaque tenant identifier.
    pub fn tenant(&self) -> &str {
        self.stable.tenant()
    }

    /// Opaque issuer identifier.
    pub fn issuer(&self) -> &str {
        self.stable.issuer()
    }

    /// Opaque key identifier.
    pub fn key(&self) -> &str {
        self.stable.key()
    }

    /// Structural classification.
    pub fn kind(&self) -> Kind {
        self.stable.kind()
    }

    /// Line shared by all revisions.
    pub fn stable(&self) -> &Stable {
        &self.stable
    }

    /// Opaque revision identifier.
    pub fn revision(&self) -> &str {
        self.revision.as_str()
    }
}
