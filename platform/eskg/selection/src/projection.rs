use eskg_associative::{Hit, Link, Relation, Signal};
use eskg_core::{Error, Key, Kind, Record, Ref, Snapshot};
use knowledge_contracts::{Admitted, Role, Site};

/// Engine-specific portion of a canonical site, compared by exact equality
/// with the owner's independent manifest. Every use also binds the outer
/// site role, integer value, original publication, target revision, roots,
/// route and position. All assigned terms are exact, never at-cut aliases.
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Input {
    /// Candidate passage, non-passage participant or evidence pin. Separate
    /// roles determine eligibility. The scalar must be the inclusion bit 1.
    Vertex(Record),
    /// Authorized membership selector including empty selections, value 1.
    Membership(Ref),
    /// Non-participating control or auxiliary evidence, value 1. This cannot
    /// be used as an endpoint unless separately enrolled.
    Control(Record),
    /// One positive integer prior score in the pinned query space. Larger
    /// scores rank first. The kernel applies its reciprocal rank transform.
    Prior(Ref),
    /// One directed mention occurrence. The site value is a nonnegative
    /// integer weight. No reverse, inferred or aggregate link is implied.
    Mention {
        /// Exact participating source.
        from: Ref,
        /// Exact participating destination.
        to: Ref,
        /// Exact extraction evidence with independent participation.
        evidence: Ref,
        /// Unique occurrence in the extraction's single mention role.
        ordinal: u32,
    },
}

impl Input {
    pub(crate) fn dependency(&self) -> &Ref {
        match self {
            Self::Vertex(record) | Self::Control(record) => &record.reference,
            Self::Membership(id) | Self::Prior(id) => id,
            Self::Mention { evidence, .. } => evidence,
        }
    }
}

pub(crate) struct Projection<'a> {
    pub graph: Snapshot,
    pub links: Vec<Link<'a>>,
    pub hits: Vec<Hit<'a>>,
    pub consumer: Ref,
}

fn participant(reference: &Ref) -> bool {
    matches!(
        reference.kind(),
        Kind::Concept
            | Kind::Event
            | Kind::Observation
            | Kind::Entity
            | Kind::Passage
    )
}

fn vertex(role: Role, record: &Record) -> bool {
    match role {
        Role::Candidate => record.reference.kind() == Kind::Passage,
        Role::Record => {
            participant(&record.reference)
                && record.reference.kind() != Kind::Passage
        },
        Role::Evidence => record.reference.kind() == Kind::Evidence,
        _ => false,
    }
}

#[derive(Default)]
struct Roster<'a> {
    records: Vec<Record>,
    selectors: Vec<Ref>,
    links: Vec<Link<'a>>,
    hits: Vec<Hit<'a>>,
}

impl<'a> Roster<'a> {
    fn enroll(&mut self, site: &'a Site<Input>) -> Result<(), Error> {
        let value =
            u32::try_from(site.value).map_err(|_| Error::InvalidTuple)?;
        match (&site.payload, site.role) {
            (Input::Vertex(record), role)
                if value == 1 && vertex(role, record) =>
            {
                self.records.push(record.clone())
            },
            (Input::Membership(id), Role::Control)
                if value == 1 && id.kind() == Kind::Selector =>
            {
                self.selectors.push(id.clone())
            },
            (Input::Control(record), Role::Control | Role::Evidence)
                if value == 1
                    && !matches!(
                        record.reference.kind(),
                        Kind::Selector | Kind::Run
                    ) => {},
            (Input::Prior(target), Role::Seed)
                if participant(target) && value > 0 =>
            {
                self.hits.push(Hit {
                    target,
                    signal: Signal::Prior(f64::from(value)),
                })
            },
            (
                Input::Mention {
                    from,
                    to,
                    evidence,
                    ordinal,
                },
                Role::Link,
            ) if participant(from)
                && participant(to)
                && evidence.kind() == Kind::Evidence =>
            {
                self.links.push(Link {
                    from,
                    to,
                    evidence,
                    ordinal: *ordinal,
                    channel: Relation::Mention,
                    weight: f64::from(value),
                })
            },
            _ => return Err(Error::InvalidTuple),
        }
        Ok(())
    }
}

pub(crate) fn project<'a>(
    admission: &'a Admitted<'_, Input>,
) -> Result<Projection<'a>, Error> {
    let context = admission.context();
    let tenant = context.tenant.as_str();
    let mut roster = Roster::default();
    for site in admission.sites() {
        if site.payload.dependency().tenant() != tenant {
            return Err(Error::Scope);
        }
        roster.enroll(site)?;
    }
    if roster.selectors.is_empty() {
        return Err(Error::Unavailable);
    }
    let consumer = Ref::new(
        tenant,
        context.scope.as_str(),
        Kind::Run,
        context.operation.as_str(),
        context.manifest.as_str(),
    )?;
    let graph = Snapshot::new(
        tenant,
        Key::new(context.scope.as_str())?,
        Key::new(context.profile.as_str())?,
        context.cut,
        context.cut,
        roster.records,
        roster.selectors,
    )?;
    Ok(Projection {
        graph,
        links: roster.links,
        hits: roster.hits,
        consumer,
    })
}
