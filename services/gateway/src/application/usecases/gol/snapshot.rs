//! Bind metadata evidence to an approved generation and authenticated actor.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::Arc;

use anyhow::{Context as _, Result, ensure};
use cedar_policy::{Context, Entity, EntityId, EntityUid};
use chrono::Timelike as _;
use galadril_ontology::archive::remote::RemoteArchive;
use galadril_ontology::authorization::{
    Access, Consistency, Descriptor, Evidence, ExecutionContext, Flow,
    Instance, InstanceEvidence, Operation, Principal, Route, TrustedRuntime,
    Versions,
};
use galadril_ontology::export::{Projection, Selection};
use galadril_ontology::{Name, Reference, SymbolRef};
use galadril_registry::gol::GolAuthorityConfig;

use super::admission::Actor;
use crate::application::usecases::authorization::QueryContext;

pub(super) struct Snapshot<'a> {
    actor: &'a Actor,
    state: Arc<ExecutionContext>,
    versions: Versions,
    consistency: Consistency,
    requirements: BTreeMap<Route, Descriptor>,
    revision: String,
    context: Context,
    context_flow: Flow,
    entities: Vec<Entity>,
    destination: galadril_ontology::QualifiedName,
    purpose: galadril_ontology::QualifiedName,
    instance_id: Box<str>,
    instance_flow: Option<Flow>,
}

/// Verified inputs shared by metadata and data authorization snapshots.
pub(super) struct SnapshotRequest<'a, 'actor> {
    pub archive: &'a RemoteArchive,
    pub access: &'a Access,
    pub actor: &'actor Actor,
    pub state: Arc<ExecutionContext>,
    pub facts: &'a QueryContext,
    pub authority: &'a GolAuthorityConfig,
    pub context_flow: &'a Flow,
}

/// Bind a data snapshot to one concrete source revision and its retained flow.
pub(super) struct DataSnapshotEvidence<'a> {
    revision: &'a str,
    flow: Option<&'a Flow>,
}

impl<'a> DataSnapshotEvidence<'a> {
    pub fn new(revision: &'a str, flow: Option<&'a Flow>) -> Result<Self> {
        ensure!(!revision.is_empty(), "GOL data binding unavailable");
        Ok(Self { revision, flow })
    }
}

enum Binding<'a> {
    Metadata,
    Data(DataSnapshotEvidence<'a>),
}

impl<'a> Snapshot<'a> {
    /// Prepare the schema-only facts for a metadata authorization decision.
    pub async fn prepare(request: SnapshotRequest<'_, 'a>) -> Result<Self> {
        ensure!(
            matches!(
                request.access.route.operation,
                Operation::Describe | Operation::DescribeTransfer
            ),
            "GOL metadata route required"
        );
        ensure!(
            request.access.instance.id.as_ref() == "__schema" &&
                request.access.instance.tenant == request.actor.tenant,
            "GOL metadata binding unavailable"
        );

        Self::build(request, Binding::Metadata).await
    }

    /// Bind data facts to an explicit revision and the admitted tenant.
    pub async fn prepare_data(
        request: SnapshotRequest<'_, 'a>,
        evidence: DataSnapshotEvidence<'_>,
    ) -> Result<Self> {
        ensure!(
            request.access.instance.id.as_ref() != "__schema" &&
                request.access.instance.tenant == request.actor.tenant,
            "GOL data binding unavailable"
        );

        Self::build(request, Binding::Data(evidence)).await
    }

    async fn build(
        request: SnapshotRequest<'_, 'a>,
        binding: Binding<'_>,
    ) -> Result<Self> {
        let SnapshotRequest {
            archive,
            access,
            actor,
            state,
            facts,
            authority,
            context_flow,
        } = request;
        let requirements = archive.requirements(&access.route).await?;
        let mut resources = BTreeMap::<&SymbolRef, EntityUid>::new();
        for (route, descriptor) in &requirements {
            ensure!(
                descriptor.fields().is_empty(),
                "GOL trusted resource attributes unavailable"
            );
            let owner = super::owner(&route.target)?;
            ensure!(
                matches!(binding, Binding::Metadata) ||
                    owner == &access.instance.owner,
                "GOL traversal provenance unavailable"
            );
            let instance = Instance {
                tenant: actor.tenant.clone(),
                owner: owner.clone(),
                id: access.instance.id.clone(),
            };
            let id =
                instance.object_id().context("GOL resource unavailable")?;
            resources.insert(
                owner,
                EntityUid::from_type_name_and_id(
                    descriptor.cedar_resource_type().clone(),
                    EntityId::new(id),
                ),
            );
        }
        let mut entities = Vec::with_capacity(resources.len() + 1);
        entities.push(Entity::new(
            actor.cedar.clone(),
            HashMap::new(),
            HashSet::new(),
        )?);
        for uid in resources.into_values() {
            entities.push(Entity::new(uid, HashMap::new(), HashSet::new())?);
        }
        let mut context = serde_json::Map::new();
        for name in authority.cedar_context.keys() {
            let value = match name.as_str() {
                "mfa" => serde_json::Value::Bool(facts.mfa_verified),
                "hour_utc" => serde_json::json!(chrono::Utc::now().hour()),
                "location" => serde_json::Value::String(
                    facts
                        .region
                        .clone()
                        .context("GOL trusted location unavailable")?,
                ),
                _ => anyhow::bail!("GOL trusted context unavailable"),
            };
            context.insert(name.to_string(), value);
        }
        let (revision, instance_flow) = match binding {
            Binding::Metadata => (archive.generation().to_string(), None),
            Binding::Data(evidence) => {
                (evidence.revision.to_owned(), evidence.flow.cloned())
            },
        };

        Ok(Self {
            actor,
            state,
            versions: archive.versions().clone(),
            requirements,
            revision,
            consistency: Consistency::FullyConsistent,
            context: Context::from_json_value(
                serde_json::Value::Object(context),
                None,
            )?,
            context_flow: context_flow.clone(),
            entities,
            destination: access.destination.clone(),
            purpose: access.purpose.clone(),
            instance_id: access.instance.id.clone(),
            instance_flow,
        })
    }

    /// Applies a revision acquired by the relationship authority for this
    /// decision.
    pub fn at_consistency(mut self, consistency: &Consistency) -> Self {
        self.consistency = consistency.clone();
        self
    }

    /// Inspect the verified obligations without loading a second archive view.
    pub(super) fn obligations(
        &self,
    ) -> impl Iterator<Item = (&Route, &Descriptor)> {
        self.requirements.iter()
    }

    /// Adds only explicitly proposed same-instance fields to a data snapshot.
    pub async fn proposed_fields(
        &mut self,
        archive: &RemoteArchive,
        fields: &BTreeSet<Name>,
        owner: &SymbolRef,
    ) -> Result<()> {
        for name in fields {
            let requirements = archive
                .requirements(&Route::new(
                    crate::application::usecases::gol::Reference::Field(
                        galadril_ontology::FieldRef::new(
                            owner.clone(),
                            name.clone(),
                        ),
                    ),
                    Operation::Write,
                ))
                .await?;
            ensure!(
                requirements.iter().all(|(route, descriptor)| super::owner(
                    &route.target
                )
                .is_ok_and(|required| required == owner) &&
                    descriptor.fields().is_empty()),
                "GOL proposed field needs authoritative state"
            );
            self.requirements.extend(requirements);
        }
        Ok(())
    }

    /// Definitions are approved separately, including self references. Their
    /// exact instances remain metadata objects rather than guessed data IDs.
    pub fn projection(
        &self,
        access: Access,
        fields: BTreeSet<Name>,
    ) -> Result<Projection> {
        let mut projection = Projection::new(Selection::new(access, fields)?);
        let mut members_by_owner =
            BTreeMap::<&SymbolRef, BTreeSet<Name>>::new();
        for route in self.requirements.keys() {
            let members = members_by_owner
                .entry(super::owner(&route.target)?)
                .or_default();
            if let Reference::Field(field) = &route.target {
                members.insert(field.name.clone());
            }
        }

        for (owner, members) in members_by_owner {
            let access = Access {
                route: Route::new(
                    owner.clone(),
                    projection.root.access.route.operation,
                ),
                instance: Instance {
                    tenant: self.actor.tenant.clone(),
                    owner: owner.clone(),
                    id: self.instance_id.clone(),
                },
                destination: self.destination.clone(),
                purpose: self.purpose.clone(),
            };
            projection
                .definitions
                .insert(owner.clone(), Selection::new(access, members)?);
        }
        Ok(projection)
    }

    fn resource(&self, owner: &SymbolRef) -> InstanceEvidence {
        InstanceEvidence {
            instance: Instance {
                tenant: self.actor.tenant.clone(),
                owner: owner.clone(),
                id: self.instance_id.clone(),
            },
            revision: self.revision.clone().into_boxed_str(),
            flow: self.instance_flow.clone(),
        }
    }
}

/// Schema metadata and business instances retain distinct object identities.
pub(super) struct Pair<'a> {
    pub metadata: Snapshot<'a>,
    pub data: Snapshot<'a>,
}

impl TrustedRuntime for Pair<'_> {
    fn computation(
        &self,
        principal: &Principal,
    ) -> Option<Arc<ExecutionContext>> {
        self.data.computation(principal)
    }

    fn verify(&self, access: &Access) -> Option<Evidence> {
        if access.instance.id.as_ref() == "__schema" {
            self.metadata.verify(access)
        } else {
            self.data.verify(access)
        }
    }
}

impl TrustedRuntime for Snapshot<'_> {
    fn computation(
        &self,
        principal: &Principal,
    ) -> Option<Arc<ExecutionContext>> {
        (principal.tenant == self.actor.tenant &&
            principal.subject_id == self.actor.subject_id &&
            principal.subject_type == self.actor.subject_type &&
            principal.issuer == self.actor.issuer)
            .then(|| Arc::clone(&self.state))
    }

    fn verify(&self, access: &Access) -> Option<Evidence> {
        let descriptor = self.requirements.get(&access.route)?;
        let owner = super::owner(&access.route.target).ok()?;
        if access.instance.tenant != self.actor.tenant ||
            access.instance.id != self.instance_id ||
            &access.instance.owner != owner ||
            access.destination != self.destination ||
            access.purpose != self.purpose
        {
            return None;
        }
        let dependencies = descriptor
            .dependencies()
            .iter()
            .map(|route| {
                Some((
                    route.clone(),
                    vec![self.resource(super::owner(&route.target).ok()?)],
                ))
            })
            .collect::<Option<BTreeMap<_, _>>>()?;
        Some(Evidence {
            principal: self.actor.principal(),
            max_clearance: self.actor.clearance.clone(),
            primary: self.resource(owner),
            dependencies,
            versions: self.versions.clone(),
            consistency: self.consistency.clone(),
            context: self.context.clone(),
            context_flow: self.context_flow.clone(),
            entities: self.entities.clone(),
            relationship_context: BTreeMap::new(),
            destination: self.destination.clone(),
            purpose: self.purpose.clone(),
        })
    }
}

#[cfg(test)]
mod evidence_tests {
    use super::*;

    #[test]
    fn data_snapshot_requires_a_concrete_revision() -> Result<()> {
        assert!(DataSnapshotEvidence::new("", None).is_err());
        let evidence = DataSnapshotEvidence::new("source-revision", None)?;
        assert_eq!(evidence.revision, "source-revision");
        assert!(evidence.flow.is_none());
        Ok(())
    }
}
