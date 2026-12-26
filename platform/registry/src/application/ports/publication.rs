//! Registry's artifact lifecycle contract for compiled GOL publications.

use anyhow::Result;
use async_trait::async_trait;
use galadril_ontology::SymbolRef;
use galadril_ontology::archive::CompiledArchive;
pub use galadril_ontology::archive::remote::{
    Generation, PublicationProvenance,
};
use galadril_ontology::authorization::Route;

/// Resolves artifacts inside a trusted tenant and ontology namespace.
#[async_trait]
pub trait GolArtifactRepository: Send + Sync {
    /// Resolves the artifacts for the given tenant and logical ontology.
    ///
    /// # Errors
    ///
    /// Returns an error if the namespace cannot be resolved.
    async fn package(
        &self,
        tenant: &str,
        ontology: &str,
    ) -> Result<Box<dyn GolPackageArtifacts>>;
}

/// Publication operations bound to one tenant and logical ontology.
#[async_trait]
pub trait GolPackageArtifacts: Send + Sync {
    /// Reads the generation currently selected for runtime use.
    ///
    /// # Errors
    ///
    /// Returns an error if the active generation cannot be determined.
    async fn active(&self) -> Result<Option<Generation>>;

    /// Opens the currently active artifact.
    ///
    /// # Errors
    ///
    /// Returns an error if the active artifact is absent or unreadable.
    async fn open(&self) -> Result<Box<dyn GolArtifact>>;

    /// Opens the requested generation only while it is active.
    ///
    /// # Errors
    ///
    /// Returns an error if that generation is unavailable or unreadable.
    async fn open_generation(
        &self,
        generation: Generation,
    ) -> Result<Box<dyn GolArtifact>>;

    /// Stages a compilation and its provenance without making it active.
    ///
    /// # Errors
    ///
    /// Returns an error if staging fails or the expected generation is stale.
    async fn stage_with_provenance(
        &self,
        archive: &CompiledArchive,
        expected: Option<Generation>,
        provenance: PublicationProvenance,
    ) -> Result<Box<dyn StagedGolPublication>>;

    /// Retires the active artifact if the expected generation still matches.
    ///
    /// # Errors
    ///
    /// Returns an error if retirement fails or observes a different
    /// generation.
    async fn deactivate(&self, expected: Option<Generation>) -> Result<()>;
}

/// An opened immutable GOL artifact and its private compilation metadata.
#[async_trait]
pub trait GolArtifact: Send + Sync {
    /// Returns the generation of this artifact.
    fn generation(&self) -> Generation;

    /// SHA-256 of the GOLC header from the trusted active manifest.
    fn archive_sha256(&self) -> [u8; 32];

    /// Static authority and module pins read from authenticated bytes.
    fn versions(&self) -> &galadril_ontology::authorization::Versions;

    /// Returns the private provenance retained with this artifact, if present.
    fn provenance(&self) -> Option<&PublicationProvenance>;

    /// Checks for explicit local permissions on a compiled route.
    ///
    /// # Errors
    ///
    /// Returns an error if the route requirements cannot be read.
    async fn has_local_permissions(&self, route: &Route) -> Result<bool>;
}

/// A staged GOL publication that can be consumed once to activate it.
#[async_trait]
pub trait StagedGolPublication: Send {
    /// Returns the private provenance retained with the staged artifact.
    fn provenance(&self) -> Option<&PublicationProvenance>;

    /// Activates this artifact by compare-and-swap against the staged base.
    ///
    /// # Errors
    ///
    /// Returns an error if the base changed or activation failed.
    async fn activate(self: Box<Self>) -> Result<Generation>;
}

/// Trusted relationship writer invoked before an artifact can become active.
#[async_trait]
pub trait MetadataProvisioner: Send + Sync {
    /// Grants only the authenticated publisher's reserved schema instances.
    ///
    /// # Errors
    ///
    /// Returns an error if the relationships could not be provisioned.
    async fn provision(
        &self,
        tenant: &str,
        ontology: &str,
        author_id: &str,
        candidates: &[SymbolRef],
    ) -> Result<()>;
}
