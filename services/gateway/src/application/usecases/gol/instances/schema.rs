use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::Access;
use galadril_ontology::export::SymbolDescription;
use galadril_ontology::instance::DefinitionPin;
use galadril_ontology::{FieldKind, Reference, SymbolRef, TypeRef};
use serde::Serialize;

use super::super::snapshot::Snapshot;
use super::super::{GolSymbol, kind, owner, resolve, symbol};
use super::service::Admission;

/// Only metadata authorized by the active artifact can reach forms.
#[derive(Serialize)]
pub(crate) struct InstanceSymbol {
    #[serde(flatten)]
    pub(crate) symbol: GolSymbol,
    pub(crate) roles: Vec<InstanceRole>,
}

#[derive(Serialize)]
pub(crate) struct InstanceRole {
    name: String,
    target: String,
    minimum: u32,
    maximum: Option<u32>,
}

impl InstanceSymbol {
    /// Only roles in the authorized metadata may participate in joins.
    pub(in crate::application::usecases::gol) fn role_target(
        &self,
        name: &str,
    ) -> Option<&str> {
        self.roles
            .iter()
            .find(|role| role.name == name)
            .map(|role| role.target.as_str())
    }
}

impl TryFrom<SymbolDescription> for InstanceSymbol {
    type Error = anyhow::Error;

    fn try_from(description: SymbolDescription) -> Result<Self> {
        let roles = description
            .roles
            .iter()
            .map(|member| {
                let key = member.role.entity.key();
                InstanceRole {
                    name: member.name.to_string(),
                    target: format!("{}::{}", key.ontology(), key.name()),
                    minimum: member.role.cardinality.min(),
                    maximum: member.role.cardinality.max(),
                }
            })
            .collect();
        Ok(Self {
            symbol: symbol(description)?,
            roles,
        })
    }
}

impl Admission<'_> {
    async fn describe(
        &self,
        target: Reference,
        complete: bool,
    ) -> Result<SymbolDescription> {
        let access =
            self.backend.metadata_access(&self.actor.tenant, target)?;
        self.project(access, complete).await
    }

    pub(super) async fn project(
        &self,
        access: Access,
        complete: bool,
    ) -> Result<SymbolDescription> {
        let prepared = Snapshot::prepare(self.request(&access))
            .await?
            .at_consistency(&self.relationships.consistency);
        self.check_bindings(&prepared)?;
        let projection = prepared.projection(access, BTreeSet::new())?;
        let description = if complete {
            self.archive
                .describe_instance_checked(
                    &projection,
                    &prepared,
                    &self.relationships,
                )
                .await
        } else {
            self.archive
                .describe_checked(&projection, &prepared, &self.relationships)
                .await
        };
        description.map_err(|_| anyhow::anyhow!("GOL metadata unavailable"))
    }

    pub(super) async fn definition(
        &self,
        ontology: &str,
        name: &str,
    ) -> Result<(DefinitionPin, SymbolDescription)> {
        let _: galadril_ontology::Name = name.parse()?;
        let target = resolve(&self.archive, &format!("{ontology}::{name}"))?;
        let description = self.describe(target, true).await?;
        let provenance = self
            .archive
            .provenance()
            .context("GOL provenance unavailable")?;
        let mut sha256 = String::with_capacity(64);
        for byte in self.archive.archive_sha256() {
            write!(sha256, "{byte:02x}")?;
        }
        let pin = DefinitionPin {
            ontology_id: ontology.into(),
            symbol: name.into(),
            module_version: owner(&description.target)?.version().to_string(),
            generation: self.archive.generation().to_string(),
            source_revision: provenance.source_revision.to_string(),
            sha256,
            kind: kind(description.kind)?.into(),
        };
        pin.check(&description)?;
        Ok((pin, description))
    }

    pub(super) async fn named_types(
        &self,
        description: &SymbolDescription,
    ) -> Result<BTreeMap<SymbolRef, SymbolDescription>> {
        let mut pending = BTreeSet::new();
        for field in &description.properties {
            match &field.kind {
                FieldKind::Key(ty) | FieldKind::Value(ty) => {
                    collect_named(ty, &mut pending)
                },
                FieldKind::OwnedAttribute { attribute, .. } => {
                    pending.insert(attribute.clone());
                },
                _ => anyhow::bail!("Unsupported property"),
            }
        }
        let mut result = BTreeMap::new();
        while let Some(target) = pending.pop_first() {
            if result.contains_key(&target) {
                continue;
            }
            ensure!(result.len() < 64, "GOL named type limit");
            let value = self.describe(target.clone().into(), false).await?;
            if let Some(ty) = &value.value_type {
                collect_named(ty, &mut pending);
            }
            result.insert(target, value);
        }
        Ok(result)
    }
}

fn collect_named(mut ty: &TypeRef, pending: &mut BTreeSet<SymbolRef>) {
    while let TypeRef::Option(inner) | TypeRef::List { element: inner, .. } =
        ty
    {
        ty = inner;
    }
    if let TypeRef::Named(name) = ty {
        pending.insert(name.clone());
    }
}
