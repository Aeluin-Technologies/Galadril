//! RustFS adapter for the Registry's compiled GOL artifact lifecycle.

use std::sync::Arc;

use anyhow::{Result, ensure};
use async_trait::async_trait;
use aws_sdk_s3::Client;
use galadril_ontology::archive::CompiledArchive;
use galadril_ontology::archive::remote::{
    RemoteArchive, RemoteOptions, RemoteStore, Staged,
};
use galadril_ontology::authorization::Route;
use galadril_ontology::{ExternalTypeRegistry, Name};
use moka::future::Cache;
use sha2::{Digest, Sha256};

use crate::application::gol::GolPublicationConfig;
use crate::application::ports::publication::{
    Generation, GolArtifact, GolArtifactRepository, GolPackageArtifacts,
    MetadataProvisioner, PublicationProvenance, StagedGolPublication,
};
use crate::domain::gol::GolAuthorityConfig;

/// Stores compiled GOL in RustFS, with a bounded cache of package handles.
pub struct RustFsGolArtifacts {
    client: Client,
    bucket: Arc<str>,
    stores: Cache<(String, String), RemoteStore>,
}

impl RustFsGolArtifacts {
    /// Creates an adapter bound to the deployment's artifact bucket.
    ///
    /// # Errors
    ///
    /// Returns an error if the artifact bucket name is empty.
    pub fn new(client: Client, bucket: impl Into<Arc<str>>) -> Result<Self> {
        let bucket = bucket.into();
        ensure!(!bucket.is_empty(), "GOL artifact bucket is required");
        Ok(Self {
            client,
            bucket,
            stores: Cache::builder().max_capacity(1024).build(),
        })
    }

    async fn store(
        &self,
        tenant: &str,
        ontology: &str,
    ) -> Result<RemoteStore> {
        let key = (tenant.to_owned(), ontology.to_owned());
        if let Some(store) = self.stores.get(&key).await {
            return Ok(store);
        }
        let namespace: Name =
            format!("t_{:x}", Sha256::digest(tenant.as_bytes())).parse()?;
        self.stores
            .try_get_with(
                key,
                RemoteStore::connect_namespace(
                    self.client.clone(),
                    &self.bucket,
                    tenant,
                    namespace,
                    ontology.parse()?,
                    RemoteOptions::default(),
                ),
            )
            .await
            .map_err(|error| anyhow::Error::new(*error))
    }
}

impl GolPublicationConfig {
    /// Installs the RustFS adapter with explicit deployment approvals.
    ///
    /// # Errors
    ///
    /// Rejects an empty bucket or an unencodable compiler profile.
    pub fn new(
        client: Client,
        bucket: impl Into<Arc<str>>,
        authority: GolAuthorityConfig,
        external_types: ExternalTypeRegistry,
        metadata: Arc<dyn MetadataProvisioner>,
    ) -> Result<Self> {
        let artifacts = RustFsGolArtifacts::new(client, bucket)?;
        Self::from_ports(
            Arc::new(artifacts),
            authority,
            external_types,
            metadata,
        )
    }
}

#[async_trait]
impl GolArtifactRepository for RustFsGolArtifacts {
    async fn package(
        &self,
        tenant: &str,
        ontology: &str,
    ) -> Result<Box<dyn GolPackageArtifacts>> {
        Ok(Box::new(self.store(tenant, ontology).await?))
    }
}

#[async_trait]
impl GolPackageArtifacts for RemoteStore {
    async fn active(&self) -> Result<Option<Generation>> {
        Ok(self.active().await?)
    }

    async fn open(&self) -> Result<Box<dyn GolArtifact>> {
        Ok(Box::new(self.open().await?))
    }

    async fn open_generation(
        &self,
        generation: Generation,
    ) -> Result<Box<dyn GolArtifact>> {
        Ok(Box::new(self.open_generation(generation).await?))
    }

    async fn stage_with_provenance(
        &self,
        archive: &CompiledArchive,
        expected: Option<Generation>,
        provenance: PublicationProvenance,
    ) -> Result<Box<dyn StagedGolPublication>> {
        Ok(Box::new(
            self.stage_with_provenance(archive, expected, provenance)
                .await?,
        ))
    }

    async fn deactivate(&self, expected: Option<Generation>) -> Result<()> {
        self.deactivate(expected).await?;
        Ok(())
    }
}

#[async_trait]
impl GolArtifact for RemoteArchive {
    fn generation(&self) -> Generation {
        self.generation()
    }

    fn archive_sha256(&self) -> [u8; 32] {
        self.archive_sha256()
    }

    fn versions(&self) -> &galadril_ontology::authorization::Versions {
        self.versions()
    }

    fn provenance(&self) -> Option<&PublicationProvenance> {
        self.provenance()
    }

    async fn has_local_permissions(&self, route: &Route) -> Result<bool> {
        let requirements = self.requirements(route).await?;
        Ok(requirements.get(route).is_some_and(|descriptor| {
            descriptor.local_permissions().len() > 0
        }))
    }
}

#[async_trait]
impl StagedGolPublication for Staged {
    fn provenance(&self) -> Option<&PublicationProvenance> {
        self.provenance()
    }

    async fn activate(self: Box<Self>) -> Result<Generation> {
        Ok((*self).activate().await?)
    }
}
