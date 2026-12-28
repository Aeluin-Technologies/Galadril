//! Compiler-owned projections for one fixed, effect-free source module.

use std::collections::BTreeMap;
use std::fmt::Write as _;

use eskg_core::{Error, Kind};
use galadril_ontology::archive::{ArchivePin, ArchiveReader, compile_archive};
use galadril_ontology::authorization::SecurityEnvironment;
use galadril_ontology::export::{
    PropertyDescription, RoleDescription, SymbolDescription,
};
use galadril_ontology::knowledge::standard_sources;
use galadril_ontology::semantic::{Environment, Project, analyze_project};
use galadril_ontology::syntax::{parse_source, parse_sources};
use galadril_ontology::validation::Contract;
use galadril_ontology::{
    Declaration, ExternalTypeRegistry, ModuleVersion, SymbolRef, Version,
};

/// Exact package input, published together with the four standard sources.
pub const CANONICAL_SOURCE: &str = include_str!("../canonical.gol");

const BINDINGS: [(&str, Kind); 12] = [
    ("Entity", Kind::Entity),
    ("Observation", Kind::Observation),
    ("Assertion", Kind::Assertion),
    ("Event", Kind::Event),
    ("Relation", Kind::Relation),
    ("Source", Kind::Source),
    ("Activity", Kind::Activity),
    ("Agent", Kind::Agent),
    ("Evidence", Kind::Evidence),
    ("Hypothesis", Kind::Hypothesis),
    ("DerivedKnowledge", Kind::DerivedKnowledge),
    ("Revision", Kind::Revision),
];

pub(crate) struct Schema {
    pub(crate) kind: Kind,
    pub(crate) description: SymbolDescription,
    pub(crate) contract: Contract,
}

/// Immutable compiler result for the bundled source and deployment profile.
pub struct Model {
    pin: ArchivePin,
    digest: String,
    schemas: BTreeMap<SymbolRef, Schema>,
    pub(crate) definitions: BTreeMap<SymbolRef, SymbolDescription>,
}

impl Model {
    /// Compile the exact standard and ESKG modules under a host profile.
    /// No source is installed, activated or authorized by this operation.
    ///
    /// # Errors
    /// Rejects invalid compilation, archive, schema or invariant contracts.
    pub fn compile(profile: &SecurityEnvironment) -> Result<Self, Error> {
        let registry = ExternalTypeRegistry::default();
        let env = Environment::new(&registry);
        let mut sources = parse_sources(standard_sources())
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| Error::InvalidTuple)?;
        // gol.operations owns effects. Only the first three standard modules
        // are in the canonical module's local type and invariant closure.
        let effects = sources.pop().ok_or(Error::Unavailable)?;
        sources.push(
            parse_source("canonical.gol", CANONICAL_SOURCE)
                .map_err(|_| Error::InvalidTuple)?,
        );
        let local = analyze_project(&sources, &env)
            .map_err(|_| Error::InvalidTuple)?;
        sources.push(effects);
        let project = analyze_project(&sources, &env)
            .map_err(|_| Error::InvalidTuple)?;
        let archive = compile_archive(&project, profile)
            .map_err(|_| Error::Unavailable)?;
        let pin = archive.pin();
        let reader = ArchiveReader::open(archive.bytes(), pin)
            .map_err(|_| Error::Unavailable)?;
        if reader.versions() != archive.versions() ||
            reader.versions().ontologies.len() != 5
        {
            return Err(Error::Unavailable);
        }
        let mut digest = String::with_capacity(64);
        for byte in pin.0 {
            write!(digest, "{byte:02x}").map_err(|_| Error::Unavailable)?;
        }
        let mut schemas = BTreeMap::new();
        for (name, kind) in BINDINGS {
            let owner = symbol("eskg.canonical", name)?;
            let description = describe(&project, &owner)?;
            if description != describe(&local, &owner)? {
                return Err(Error::Conflict);
            }
            let contract = Contract::local_invariants(&local, &owner)
                .map_err(|_| Error::InvalidTuple)?;
            schemas.insert(
                owner,
                Schema {
                    kind,
                    description,
                    contract,
                },
            );
        }
        let attitude = symbol("gol.evidence", "Attitude")?;
        let description = describe(&project, &attitude)?;
        if description != describe(&local, &attitude)? {
            return Err(Error::Conflict);
        }
        Ok(Self {
            pin,
            digest,
            schemas,
            definitions: BTreeMap::from([(attitude, description)]),
        })
    }

    /// GOLC header pin. Independent publication approval remains mandatory.
    pub fn pin(&self) -> ArchivePin {
        self.pin
    }

    /// Canonical lowercase GOLC pin used by GOL instance definitions.
    pub fn digest(&self) -> &str {
        &self.digest
    }

    pub(crate) fn schema(&self, owner: &SymbolRef) -> Result<&Schema, Error> {
        self.schemas.get(owner).ok_or(Error::InvalidTuple)
    }
}

fn symbol(module: &str, name: &str) -> Result<SymbolRef, Error> {
    Ok(ModuleVersion::new(
        module.parse().map_err(|_| Error::InvalidKey)?,
        Version::new(1, 0, 0),
    )
    .reference(name.parse().map_err(|_| Error::InvalidKey)?))
}

fn describe(
    project: &Project,
    owner: &SymbolRef,
) -> Result<SymbolDescription, Error> {
    let declaration = project
        .modules()
        .get(owner.key().ontology())
        .and_then(|module| module.resolve_local(owner))
        .ok_or(Error::InvalidTuple)?;
    let mut description = SymbolDescription {
        target: owner.clone().into(),
        kind: declaration.kind(),
        value_type: None,
        properties: Vec::new(),
        roles: Vec::new(),
        variants: Default::default(),
    };
    let fields = match declaration {
        Declaration::Entity(entity) => &entity.fields,
        Declaration::Relation(relation) => {
            description.roles = relation
                .roles
                .iter()
                .map(|(name, role)| RoleDescription {
                    name: name.clone(),
                    role: role.clone(),
                })
                .collect();
            &relation.fields
        },
        Declaration::Enum(domain) => {
            description.variants = domain.variants.clone();
            return Ok(description);
        },
        _ => return Err(Error::InvalidTuple),
    };
    description.properties = fields
        .iter()
        .map(|(name, field)| PropertyDescription {
            name: name.clone(),
            kind: field.kind.clone(),
        })
        .collect();
    Ok(description)
}
