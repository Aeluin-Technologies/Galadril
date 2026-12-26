//! Commands, projections and deployment approvals for GOL use cases.

use std::sync::Arc;

use galadril_ontology::ExternalTypeRegistry;
use serde::{Deserialize, Serialize};

use crate::application::ports::publication::{
    GolArtifactRepository, MetadataProvisioner,
};
use crate::domain::gol::{
    GolAuthorityConfig, GolDiagnostic, GolFile, GolPackageOrigin,
};

/// Deployment approvals and the ports used to publish compiled GOL.
#[derive(Clone)]
pub struct GolPublicationConfig {
    pub(super) artifacts: Arc<dyn GolArtifactRepository>,
    pub(super) authority: GolAuthorityConfig,
    pub(super) plans: Arc<super::linkage::Plans>,
    pub(super) compiler: crate::domain::gol::GolCompilerProfile,
    pub(super) external_types: ExternalTypeRegistry,
    pub(super) metadata: Arc<dyn MetadataProvisioner>,
}

impl GolPublicationConfig {
    /// Wires the trusted publication ports and compiler approvals.
    ///
    /// # Errors
    ///
    /// Rejects a deployment without a reproducible compiler profile.
    pub fn from_ports(
        artifacts: Arc<dyn GolArtifactRepository>,
        authority: GolAuthorityConfig,
        external_types: ExternalTypeRegistry,
        metadata: Arc<dyn MetadataProvisioner>,
    ) -> anyhow::Result<Self> {
        Ok(Self {
            compiler: authority.compiler_profile()?,
            plans: Arc::new(super::linkage::Plans::new()),
            artifacts,
            authority,
            external_types,
            metadata,
        })
    }

    pub(super) fn approves(
        &self,
        archive: &dyn crate::application::ports::publication::GolArtifact,
    ) -> bool {
        let versions = archive.versions();
        self.compiler.accepts(versions) &&
            archive
                .provenance()
                .is_some_and(|p| p.modules == versions.ontologies)
    }
}

/// Bounded source-authoring input; syntax errors are intentionally saveable.
pub struct SaveGolOntology<'a> {
    /// Authenticated tenant selected by Gateway.
    pub tenant_id: &'a str,
    /// Qualified logical identity of the package's primary module.
    pub ontology_id: &'a str,
    /// Catalog display name, available only through catalog permissions.
    pub display_name: &'a str,
    /// Complete replacement source package.
    pub files: Vec<GolFile>,
    /// Authenticated author supplied by Gateway.
    pub author: &'a str,
    /// Required immutable tenant head for replacement; absent creates only.
    pub expected_revision: Option<&'a str>,
    /// Supplied only for installation from an operator-deployed plugin.
    pub origin: Option<GolPackageOrigin>,
}

/// Catalog metadata without authored source or symbol names.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GolSummary {
    /// Logical ontology package identity.
    pub ontology_id: String,
    /// Human-readable catalog name.
    pub display_name: String,
    /// Immutable lakeFS tenant snapshot containing this source package.
    pub source_revision: String,
    /// Generation selected exclusively by the RustFS manifest.
    pub active_generation: Option<String>,
    /// Source revision pinned by the active RustFS manifest.
    pub active_source_revision: Option<String>,
    /// Draft, published or unapproved. Source validation is independent.
    pub status: String,
    /// Origin of the installed base source, retained through tenant edits.
    #[serde(default)]
    pub origin: Option<GolPackageOrigin>,
}

/// A module dependency pinned through an active immutable generation.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GolDependency {
    /// Imported module identity.
    pub ontology_id: String,
    /// Published generation used during compilation.
    pub generation: String,
    /// Immutable source revision represented by that generation.
    pub source_revision: String,
}

/// Private, incrementally disclosed source-package dependency plan.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GolDependencyPreview {
    /// Package owners whose sources have not yet been authorized.
    pub required_owners: Vec<String>,
    /// Exact immutable plan, absent until every required owner is admitted.
    pub plan_pin: Option<String>,
    /// Version pins disclosed only after authorizing their source packages.
    pub dependencies: Vec<GolDependency>,
}

/// Trusted Gateway approval, never accepted from GraphQL arguments.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GolCompileApproval {
    /// Fingerprint of source, dependency generations and host approvals.
    pub plan_pin: String,
    /// Source-package identities admitted by the live authoring gate.
    pub approved_owners: Vec<String>,
}

/// Source workspace, disclosed only to authorized source authors.
#[derive(Debug, Serialize, Deserialize)]
pub struct GolWorkspace {
    /// Source and active-generation metadata.
    pub summary: GolSummary,
    /// Complete source package in deterministic path order.
    pub files: Vec<GolFile>,
    /// Last requested compilation diagnostics; workspace reads do not
    /// compile.
    pub diagnostics: Vec<GolDiagnostic>,
    /// Dependencies are populated by explicit validation.
    pub dependencies: Vec<GolDependency>,
}

/// Compilation outcome bound to the exact submitted immutable revision.
#[derive(Debug, Serialize, Deserialize)]
pub struct GolValidation {
    /// Logical ontology package identity.
    pub ontology_id: String,
    /// Immutable source revision that was checked.
    pub source_revision: String,
    /// `valid`, `invalid`, or `pending_authority`.
    pub status: String,
    /// Source-localized compiler or approval diagnostics.
    pub diagnostics: Vec<GolDiagnostic>,
    /// Exact dependency selections used by this validation.
    pub dependencies: Vec<GolDependency>,
}

/// Publication receipt from the atomic RustFS manifest update.
#[derive(Debug, Serialize, Deserialize)]
pub struct GolPublication {
    /// Logical ontology identity.
    pub ontology_id: String,
    /// Immutable lakeFS source revision.
    pub source_revision: String,
    /// Newly activated generation.
    pub generation: String,
}
