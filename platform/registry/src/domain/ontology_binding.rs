//! An operator binds shared business contexts to exactly one package
//! publisher.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};

use super::capabilities::{ReleaseSet, capability_namespace};
use super::frontend::FrontendDescriptor;
use super::gol::GolPackageOrigin;
use super::source_schema::valid_sha256;
use super::state::GolSourceRecord;

#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct OntologyBinding {
    pub(crate) ontology_id: String,
    origin: GolPackageOrigin,
    #[serde(skip_serializing_if = "Option::is_none")]
    source_sha256: Option<String>,
}

impl OntologyBinding {
    pub(super) fn external(
        ontology_id: String,
        origin: GolPackageOrigin,
    ) -> Self {
        Self {
            ontology_id,
            origin,
            source_sha256: None,
        }
    }

    pub(crate) fn validate(
        &self,
        id: &str,
        version: &str,
        frontend: Option<&FrontendDescriptor>,
    ) -> Result<()> {
        self.origin.validate()?;
        let context = frontend
            .and_then(FrontendDescriptor::business_context)
            .context("Missing approved business context")?;
        ensure!(
            context.ontology_id == self.ontology_id,
            "Ontology approval does not match the business context"
        );
        if self.origin.plugin_id == capability_namespace(id) {
            ensure!(
                self.origin.plugin_version == version &&
                    self.source_sha256.as_deref().is_some_and(valid_sha256),
                "Missing package digest or incorrect owner version"
            );
        } else {
            ensure!(
                self.source_sha256.is_none(),
                "Only a package owner can approve its source"
            );
        }
        Ok(())
    }

    pub(crate) fn publication_key(&self) -> (&str, &str, &str) {
        (
            &self.ontology_id,
            &self.origin.plugin_version,
            &self.origin.package_version,
        )
    }

    pub(crate) fn owns(&self, id: &str) -> bool {
        self.origin.plugin_id == capability_namespace(id)
    }

    /// An ordinary publication can reproduce the reviewed source. An
    /// explicitly attributed publication must also preserve the package's
    /// exact origin.
    pub(crate) fn admits(&self, source: &GolSourceRecord) -> bool {
        source.ontology_id == self.ontology_id &&
            source.deletion_base.is_none() &&
            source
                .origin
                .as_ref()
                .is_none_or(|origin| origin == &self.origin) &&
            self.source_sha256.as_ref() == Some(&source.source_digest)
    }
}

impl ReleaseSet {
    pub(crate) fn ontology_owner(
        &self,
        id: &str,
        version: &str,
    ) -> Result<Option<&OntologyBinding>> {
        let Some(approval) = self.approved_release(id, version) else {
            return Ok(None);
        };
        let Some(pin) = &approval.ontology_binding else {
            return Ok(None);
        };
        if pin.owns(id) {
            return Ok(Some(pin));
        }
        let mut providers = approval
            .installation
            .iter()
            .flat_map(|schema| schema.dependencies())
            .filter(|(provider, release)| {
                pin.owns(provider) && *release == pin.origin.plugin_version
            })
            .filter_map(|(provider, release)| {
                self.approved_release(provider, release)?
                    .ontology_binding
                    .as_ref()
            })
            .filter(|owner| {
                owner.ontology_id == pin.ontology_id &&
                    owner.origin == pin.origin &&
                    owner.source_sha256.is_some()
            });
        let provider = providers
            .next()
            .context("Missing approved package owner dependency")?;
        ensure!(
            providers.next().is_none(),
            "Ambiguous approved package owner dependency"
        );
        Ok(Some(provider))
    }

    pub(crate) fn validate_ontology_bindings(&self) -> Result<()> {
        let mut publishers = BTreeMap::new();
        let mut packages = BTreeMap::new();
        for (id, versions) in &self.approvals {
            for version in versions.keys() {
                if let Some(owner) = self.ontology_owner(id, version)? {
                    let ontology = &owner.ontology_id;
                    let publisher = &owner.origin.plugin_id;
                    let package = &owner.origin.package_version;
                    ensure!(
                        publishers
                            .insert(ontology, publisher)
                            .is_none_or(|previous| previous == publisher),
                        "Repeated package publisher"
                    );
                    ensure!(
                        packages
                            .insert((ontology, package), &owner.source_sha256)
                            .is_none_or(
                                |previous| previous == &owner.source_sha256
                            ),
                        "Conflicting source pins for the same package version"
                    );
                }
            }
        }
        for (id, versions) in &self.approvals {
            for approval in versions.values() {
                if approval.ontology_binding.is_none() &&
                    let Some(ontology) = &approval.context_ontology &&
                    let Some(owner) = publishers.get(ontology)
                {
                    ensure!(
                        capability_namespace(id) == owner.as_str(),
                        "Missing external ontology dependency"
                    );
                }
            }
        }
        Ok(())
    }
}
