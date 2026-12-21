//! lakeFS transport; S3 and repository resolution never cross this boundary.

use std::collections::BTreeMap;
use std::collections::hash_map::RandomState;
use std::hash::BuildHasher;
use std::time::Duration;

use anyhow::{Context, Result, bail, ensure};
use async_trait::async_trait;
use aws_sdk_s3::Client as S3Client;
use aws_sdk_s3::config::{Credentials, Region};
use aws_sdk_s3::primitives::ByteStream;
use aws_sdk_s3::types::{Delete, ObjectIdentifier};
use moka::future::Cache;
use reqwest::{Client, StatusCode};
use secrecy::{ExposeSecret, SecretString};
use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use tokio::sync::{Mutex, MutexGuard};

use crate::application::ports::revision::{
    RevisionStore, Snapshot, TenantPage, TenantSnapshot,
    validate_discovery_page,
};
use crate::domain::identity::{valid_revision, valid_tenant};
use crate::domain::plugin_archive::{MAX_ARCHIVE_BYTES, PluginArchiveRecord};
use crate::domain::state::{
    GolBindingRecord, GolSourceRecord, PipelineRecord, TenantState,
};

// This key cannot pass tenant validation or appear in runtime discovery.
const PLATFORM_MODELS: &str = ".platform-models";

fn storage_scope(id: &str) -> bool {
    id == PLATFORM_MODELS || valid_tenant(id)
}

const SCOPE_MARKER: &str = "_registry/tenant.json";

/// Recognize only the exact, decoded Registry markers in shared bucket events.
/// The platform scope is never a valid pipeline tenant.
pub fn is_scope_marker(key: &str) -> bool {
    key.split_once('/').is_some_and(|(scope, path)| {
        path == SCOPE_MARKER && storage_scope(scope)
    })
}

const ONTOLOGY_STATE_PATH: &str = "gol/sources.json";
const PIPELINE_STATE_PATH: &str = "pipeline/state.json";
const TENANT_MARKER_VERSION: u8 = 1;
const WRITE_WITNESS_PATH: &str = "_registry/write.json";
const MAX_STATE_BYTES: usize = 32 * 1024 * 1024;
const TENANT_CACHE_CAPACITY: u64 = 1_024;
const TENANT_CACHE_TTL: Duration = Duration::from_secs(10);
const TENANT_LOCK_STRIPES: usize = 64;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
/// Registry-owned lakeFS connection and physical S3 namespace settings.
pub struct LakeFsConfig {
    /// lakeFS HTTP API endpoint.
    pub endpoint: String,
    /// lakeFS service access key.
    pub access_key: String,
    /// lakeFS service secret key.
    pub secret_key: SecretString,
    /// Prefix for opaque per-tenant lakeFS repository names.
    pub repository_prefix: String,
    /// Registry-exclusive S3 namespace prefix used by lakeFS.
    pub storage_namespace: String,
    #[serde(default = "default_branch")]
    /// Registry-owned mutable branch whose commits are public revision IDs.
    pub branch: String,
}

#[derive(Debug)]
/// Registry-owned S3 connection used only for tenant markers and GDPR purge.
pub struct S3Config {
    /// S3-compatible HTTP endpoint.
    pub endpoint: String,
    /// S3 signing region.
    pub region: String,
    /// S3 service access key.
    pub access_key: String,
    /// S3 service secret key.
    pub secret_key: SecretString,
}

fn default_branch() -> String {
    "main".to_owned()
}

/// lakeFS implementation that keeps repository and S3 resolution server-side.
pub struct LakeFsStore {
    config: LakeFsConfig,
    http: Client,
    directory: S3TenantDirectory,
    tenant_cache: Cache<String, Option<TenantMarker>>,
    lock_hasher: RandomState,
    locks: [Mutex<()>; TENANT_LOCK_STRIPES],
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct TenantMarker {
    version: u8,
    tenant_id: String,
    repository: String,
}

#[derive(Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct PipelineState {
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    sources: BTreeMap<String, crate::domain::acquisition::Source>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    model_profile_revision: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    model_profile: Option<crate::domain::models::ModelProfile>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    analytic_artifacts: BTreeMap<String, crate::domain::state::AnalyticRecord>,
    #[serde(default)]
    pipelines: BTreeMap<String, PipelineRecord>,
    #[serde(default)]
    bindings: BTreeMap<String, GolBindingRecord>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    capability_activations: crate::domain::activation::CapabilityActivations,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    plugin_archives: BTreeMap<String, PluginArchiveRecord>,
}

#[derive(Serialize)]
struct PipelineStateRef<'a> {
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    sources: &'a BTreeMap<String, crate::domain::acquisition::Source>,
    #[serde(skip_serializing_if = "Option::is_none")]
    model_profile_revision: &'a Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    model_profile: &'a Option<crate::domain::models::ModelProfile>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    analytic_artifacts:
        &'a BTreeMap<String, crate::domain::state::AnalyticRecord>,
    pipelines: &'a BTreeMap<String, PipelineRecord>,
    bindings: &'a BTreeMap<String, GolBindingRecord>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    capability_activations:
        &'a crate::domain::activation::CapabilityActivations,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    plugin_archives: &'a BTreeMap<String, PluginArchiveRecord>,
}

#[derive(Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct OntologyState {
    #[serde(default)]
    ontologies: BTreeMap<String, GolSourceRecord>,
}

#[derive(Serialize)]
struct OntologyStateRef<'a> {
    ontologies: &'a BTreeMap<String, GolSourceRecord>,
}

/// Direct S3 boundary used for physical tenant existence and GDPR erasure.
pub struct S3TenantDirectory {
    client: S3Client,
    bucket: String,
    prefix: String,
}

#[derive(Deserialize)]
struct LakeFsRef {
    id: String,
}

#[derive(Deserialize)]
struct LakeFsBranch {
    commit_id: String,
}

#[derive(Deserialize)]
struct LakeFsMerge {
    reference: String,
}

impl LakeFsStore {
    /// Shares validated backend credentials with the separate artifact bucket.
    pub fn artifact_client(&self) -> S3Client {
        self.directory.client.clone()
    }

    /// Validates storage configuration and builds a bounded HTTP client.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid lakeFS endpoint, repository prefix,
    /// branch, credentials, or S3 namespace or client configuration. HTTP
    /// client construction errors are propagated.
    pub fn new(config: LakeFsConfig, s3: S3Config) -> Result<Self> {
        let endpoint = reqwest::Url::parse(&config.endpoint)?;
        ensure!(
            matches!(endpoint.scheme(), "http" | "https") &&
                endpoint.host_str().is_some() &&
                endpoint.username().is_empty() &&
                endpoint.password().is_none() &&
                matches!(endpoint.path(), "" | "/") &&
                endpoint.query().is_none() &&
                endpoint.fragment().is_none(),
            "invalid lakeFS endpoint"
        );
        ensure!(
            valid_segment(&config.repository_prefix),
            "invalid repository prefix"
        );
        ensure!(valid_segment(&config.branch), "invalid lakeFS branch");
        ensure!(
            !config.access_key.is_empty() && config.access_key.len() <= 256,
            "invalid lakeFS access key"
        );
        ensure!(
            !config.secret_key.expose_secret().is_empty(),
            "invalid lakeFS secret key"
        );
        ensure!(
            config.storage_namespace.starts_with("s3://") &&
                config.storage_namespace.ends_with('/'),
            "lakeFS storage namespace must be an S3 prefix ending in slash"
        );
        let http = Client::builder()
            .timeout(Duration::from_secs(30))
            .connect_timeout(Duration::from_secs(5))
            .redirect(reqwest::redirect::Policy::none())
            .build()?;
        let directory = S3TenantDirectory::new(s3, &config.storage_namespace)?;
        Ok(Self {
            config,
            http,
            directory,
            tenant_cache: Cache::builder()
                .max_capacity(TENANT_CACHE_CAPACITY)
                .time_to_live(TENANT_CACHE_TTL)
                .build(),
            lock_hasher: RandomState::new(),
            locks: std::array::from_fn(|_| Mutex::new(())),
        })
    }

    /// Derives an opaque repository name from a validated tenant identity.
    ///
    /// # Errors
    ///
    /// Returns an error if `tenant_id` does not use the bounded Registry
    /// tenant ID format.
    pub fn repository_for_tenant(&self, tenant_id: &str) -> Result<String> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        self.repository_for_scope(tenant_id)
    }

    fn repository_for_scope(&self, tenant_id: &str) -> Result<String> {
        ensure!(storage_scope(tenant_id), "Invalid storage scope");
        let digest = Sha256::digest(tenant_id.as_bytes());
        Ok(format!("{}-{:x}", self.config.repository_prefix, digest)
            .chars()
            .take(63)
            .collect())
    }

    fn namespace_for_tenant(&self, tenant_id: &str) -> Result<String> {
        ensure!(storage_scope(tenant_id), "invalid tenant ID");
        Ok(format!(
            "{}{tenant_id}/_lakefs/",
            self.config.storage_namespace
        ))
    }

    fn marker_key(&self, tenant_id: &str) -> Result<String> {
        ensure!(storage_scope(tenant_id), "invalid tenant ID");
        Ok(format!("{tenant_id}/{SCOPE_MARKER}"))
    }

    async fn marker(&self, tenant_id: &str) -> Result<Option<TenantMarker>> {
        ensure!(storage_scope(tenant_id), "invalid tenant ID");
        if let Some(marker) = self.tenant_cache.get(tenant_id).await {
            tracing::debug!(
                tenant_id,
                exists = marker.is_some(),
                "registry_tenant_cache_hit"
            );
            return Ok(marker);
        }
        let Some(payload) =
            self.directory.read(&self.marker_key(tenant_id)?).await?
        else {
            self.tenant_cache.insert(tenant_id.to_owned(), None).await;
            tracing::debug!(tenant_id, "registry_tenant_marker_missing");
            return Ok(None);
        };
        let marker = self.decode_marker(&payload)?;
        self.validate_marker(tenant_id, &marker)?;
        self.tenant_cache
            .insert(tenant_id.to_owned(), Some(marker.clone()))
            .await;
        tracing::debug!(tenant_id, "registry_tenant_marker_validated");
        Ok(Some(marker))
    }

    fn decode_marker(&self, payload: &[u8]) -> Result<TenantMarker> {
        ensure!(payload.len() <= 4096, "tenant marker exceeds safety limit");
        let marker: TenantMarker = serde_json::from_slice(payload)
            .context("invalid tenant marker")?;
        Ok(marker)
    }

    fn validate_marker(
        &self,
        tenant_id: &str,
        marker: &TenantMarker,
    ) -> Result<()> {
        ensure!(
            marker.version == TENANT_MARKER_VERSION &&
                marker.tenant_id == tenant_id &&
                marker.repository ==
                    self.repository_for_scope(tenant_id)?,
            "tenant marker integrity check failed"
        );
        Ok(())
    }

    async fn require_tenant(&self, tenant_id: &str) -> Result<TenantMarker> {
        self.marker(tenant_id).await?.context("tenant unavailable")
    }

    async fn tenant_lock(
        &self,
        tenant_id: &str,
    ) -> Result<MutexGuard<'_, ()>> {
        ensure!(storage_scope(tenant_id), "invalid tenant ID");
        let hash = self.lock_hasher.hash_one(tenant_id);
        let stripe = usize::try_from(
            hash % u64::try_from(TENANT_LOCK_STRIPES)
                .context("tenant lock stripe count exceeds u64")?,
        )
        .context("tenant lock stripe index exceeds usize")?;
        let lock = self
            .locks
            .get(stripe)
            .context("tenant lock stripe unavailable")?;
        Ok(lock.lock().await)
    }

    async fn ensure_tenant_scope(
        &self,
        tenant_id: &str,
    ) -> Result<TenantSnapshot> {
        ensure!(storage_scope(tenant_id), "invalid tenant ID");
        let _guard = self.tenant_lock(tenant_id).await?;
        if let Some(marker) = self.marker(tenant_id).await? {
            return Ok(TenantSnapshot {
                revision_id: self.branch_head(&marker.repository).await?,
            });
        }
        let repository = self.ensure_repository(tenant_id).await?;
        let revision_id = self.branch_head(&repository).await?;
        let marker = TenantMarker {
            version: TENANT_MARKER_VERSION,
            tenant_id: tenant_id.to_owned(),
            repository,
        };
        self.directory
            .write(&self.marker_key(tenant_id)?, serde_json::to_vec(&marker)?)
            .await?;
        self.tenant_cache
            .insert(tenant_id.to_owned(), Some(marker))
            .await;
        tracing::info!(tenant_id, revision_id, "registry_tenant_initialized");
        Ok(TenantSnapshot { revision_id })
    }

    async fn load_scope(
        &self,
        tenant_id: &str,
        revision_id: Option<&str>,
    ) -> Result<Snapshot> {
        ensure!(storage_scope(tenant_id), "invalid tenant ID");
        if let Some(value) = revision_id {
            ensure!(valid_revision(value), "invalid revision ID");
        }
        let repository = self.require_tenant(tenant_id).await?.repository;
        let revision = match revision_id {
            Some(value) => value.to_owned(),
            None => self.branch_head(&repository).await?,
        };
        let state = self.read_state(&repository, &revision).await?;
        Snapshot::loaded(revision, state)
    }

    async fn commit_scope(
        &self,
        tenant_id: &str,
        expected_revision_id: &str,
        state: &TenantState,
        author: &str,
        message: &str,
    ) -> Result<String> {
        ensure!(
            valid_revision(expected_revision_id),
            "invalid expected revision ID"
        );
        ensure!(!author.is_empty() && author.len() <= 256, "invalid author");
        ensure!(
            !message.is_empty() && message.len() <= 4096,
            "invalid message"
        );
        let guard = self.tenant_lock(tenant_id).await?;
        let repository = self.require_tenant(tenant_id).await?.repository;
        let head = self.branch_head(&repository).await?;
        ensure!(head == expected_revision_id, "registry revision changed");
        let branch =
            format!("registry-write-{}", uuid::Uuid::new_v4().simple());
        let created=self.authorize(self.http.post(self.url(&format!("repositories/{repository}/branches")))).json(&json!({"name":branch,"source":expected_revision_id,"hidden":true})).send().await?;
        ensure!(
            created.status().is_success(),
            "lakeFS private branch creation failed"
        );
        let result = self
            .commit_isolated(
                &repository,
                &branch,
                expected_revision_id,
                state,
                author,
                message,
            )
            .await;

        // The write attempt has finished. Cleanup addresses only this
        // write's branch and can run alongside later tenant operations.
        drop(guard);
        if let Err(_cleanup_error) =
            self.discard_write_branch(&repository, &branch).await
        {
            tracing::error!(event.name="registry.write_branch_cleanup_failed",write_branch=%branch);
        }
        if let Ok(revision) = &result {
            tracing::info!(tenant_id,revision_id=%revision,"registry_revision_committed");
        }
        result
    }

    async fn ensure_repository(&self, tenant_id: &str) -> Result<String> {
        let repository = self.repository_for_scope(tenant_id)?;
        let branch_url = self.url(&format!(
            "repositories/{repository}/branches/{}",
            self.config.branch
        ));
        let response =
            self.authorize(self.http.get(&branch_url)).send().await?;
        if response.status().is_success() {
            return Ok(repository);
        }
        ensure!(
            response.status() == StatusCode::NOT_FOUND,
            "lakeFS branch lookup failed"
        );
        let create = self
            .authorize(self.http.post(self.url("repositories")))
            .json(&json!({
                "name": repository,
                "storage_namespace": self.namespace_for_tenant(tenant_id)?,
                "default_branch": self.config.branch,
                "sample_data": false,
            }))
            .send()
            .await?;
        ensure!(
            create.status().is_success() ||
                create.status() == StatusCode::CONFLICT,
            "lakeFS repository provisioning failed"
        );
        Ok(repository)
    }

    async fn delete_repository(&self, repository: &str) -> Result<()> {
        let response = self
            .authorize(
                self.http
                    .delete(self.url(&format!("repositories/{repository}"))),
            )
            .send()
            .await?;
        ensure!(
            response.status().is_success() ||
                response.status() == StatusCode::NOT_FOUND,
            "lakeFS repository deletion failed"
        );
        Ok(())
    }

    async fn branch_head(&self, repository: &str) -> Result<String> {
        let response = self
            .authorize(self.http.get(self.url(&format!(
                "repositories/{repository}/branches/{}",
                self.config.branch
            ))))
            .send()
            .await?;
        ensure!(
            response.status().is_success(),
            "lakeFS branch lookup failed"
        );
        let head = response.json::<LakeFsBranch>().await?.commit_id;
        ensure!(valid_revision(&head), "lakeFS returned invalid branch head");
        Ok(head)
    }

    fn authorize(
        &self,
        request: reqwest::RequestBuilder,
    ) -> reqwest::RequestBuilder {
        request.basic_auth(
            &self.config.access_key,
            Some(self.config.secret_key.expose_secret()),
        )
    }

    fn url(&self, path: &str) -> String {
        format!(
            "{}/api/v1/{path}",
            self.config.endpoint.trim_end_matches('/')
        )
    }

    async fn read_artifact<T>(
        &self,
        repository: &str,
        reference: &str,
        path: &str,
    ) -> Result<T>
    where
        T: Default + DeserializeOwned,
    {
        let mut response = self
            .authorize(
                self.http
                    .get(self.url(&format!(
                        "repositories/{repository}/refs/{reference}/objects"
                    )))
                    .query(&[("path", path)]),
            )
            .send()
            .await?;
        if response.status() == StatusCode::NOT_FOUND {
            return Ok(T::default());
        }
        ensure!(
            response.status().is_success(),
            "lakeFS artifact read failed"
        );
        let content_length = response
            .content_length()
            .context("lakeFS artifact response length is required")?;
        ensure!(
            content_length <= MAX_STATE_BYTES as u64,
            "registry state exceeds safety limit"
        );
        let capacity = usize::try_from(content_length)
            .context("registry state response length is unsupported")?;
        let mut payload = Vec::with_capacity(capacity);
        while let Some(chunk) = response.chunk().await? {
            let next_length = payload
                .len()
                .checked_add(chunk.len())
                .context("registry state size overflow")?;
            ensure!(
                next_length <= MAX_STATE_BYTES,
                "registry state exceeds safety limit"
            );
            payload.extend_from_slice(&chunk);
        }
        serde_json::from_slice(&payload)
            .context("invalid Registry state artifact")
    }

    async fn read_state(
        &self,
        repository: &str,
        reference: &str,
    ) -> Result<TenantState> {
        let pipeline: PipelineState = self
            .read_artifact(repository, reference, PIPELINE_STATE_PATH)
            .await?;
        let ontology: OntologyState = self
            .read_artifact(repository, reference, ONTOLOGY_STATE_PATH)
            .await?;
        for (id, record) in &ontology.ontologies {
            ensure!(
                id == &record.ontology_id &&
                    valid_source_digest(&record.source_digest),
                "invalid Registry source catalog"
            );
            let paths = record
                .paths
                .iter()
                .map(|path| crate::domain::gol::GolFile {
                    path: path.clone(),
                    text: String::new(),
                })
                .collect::<Vec<_>>();
            crate::domain::gol::validate_files(&paths)?;
        }
        Ok(TenantState {
            model_profile_revision: pipeline.model_profile_revision,
            model_profile: pipeline.model_profile,
            sources: pipeline.sources,
            analytic_artifacts: pipeline.analytic_artifacts,
            pipelines: pipeline.pipelines,
            ontologies: ontology.ontologies,
            bindings: pipeline.bindings,
            capability_activations: pipeline.capability_activations,
            plugin_archives: pipeline.plugin_archives,
        })
    }

    #[tracing::instrument(
        skip_all,
        fields(operation = "registry.gol.source_read")
    )]
    async fn read_gol_sources(
        &self,
        repository: &str,
        reference: &str,
        ontology_id: &str,
    ) -> Result<Vec<crate::domain::gol::GolFile>> {
        let catalog: OntologyState = self
            .read_artifact(repository, reference, ONTOLOGY_STATE_PATH)
            .await?;
        let record = catalog
            .ontologies
            .get(ontology_id)
            .filter(|record| record.deletion_base.is_none())
            .context("ontology unavailable")?;
        ensure!(
            record.ontology_id == ontology_id,
            "invalid Registry source catalog"
        );
        ensure!(
            valid_source_digest(&record.source_digest),
            "invalid Registry source digest"
        );
        let mut files = record
            .paths
            .iter()
            .map(|path| crate::domain::gol::GolFile {
                path: path.clone(),
                text: String::new(),
            })
            .collect::<Vec<_>>();
        crate::domain::gol::validate_files(&files)?;
        let mut total = 0usize;
        for file in &mut files {
            let path =
                source_path(ontology_id, &record.source_digest, &file.path);
            let url = self.url(&format!(
                "repositories/{repository}/refs/{reference}/objects"
            ));
            let request = self.http.get(url).query(&[("path", path.as_str())]);
            let mut response = self.authorize(request).send().await?;
            ensure!(response.status().is_success(), "GOL source unavailable");
            let length = response
                .content_length()
                .filter(|bytes| *bytes <= 1024 * 1024)
                .context("GOL source exceeds byte budget")?;
            let mut bytes = Vec::with_capacity(usize::try_from(length)?);
            while let Some(chunk) = response.chunk().await? {
                total = total
                    .checked_add(chunk.len())
                    .filter(|total| *total <= 4 * 1024 * 1024)
                    .context("GOL package exceeds byte budget")?;
                ensure!(
                    bytes
                        .len()
                        .checked_add(chunk.len())
                        .is_some_and(|size| size <= 1024 * 1024),
                    "GOL source exceeds byte budget"
                );
                bytes.extend_from_slice(&chunk);
            }
            file.text =
                String::from_utf8(bytes).context("GOL source is not UTF-8")?;
        }
        crate::domain::gol::validate_files(&files)?;
        ensure!(
            crate::domain::gol::source_digest(&files)? == record.source_digest,
            "GOL source integrity check failed"
        );
        tracing::debug!(
            event.name = "registry.gol.source_opened",
            file_count = files.len(),
            byte_count = total
        );
        Ok(files)
    }

    async fn commit_isolated(
        &self,
        repository: &str,
        branch: &str,
        expected: &str,
        state: &TenantState,
        author: &str,
        message: &str,
    ) -> Result<String> {
        for (sha256, archive) in &state.plugin_archives {
            if archive.payload.is_empty() {
                continue;
            }
            ensure!(
                valid_source_digest(sha256) &&
                    sha256 == &archive.receipt.sha256 &&
                    archive.payload.len() == archive.compressed_bytes &&
                    archive.payload.len() <= MAX_ARCHIVE_BYTES &&
                    format!("{:x}", Sha256::digest(&archive.payload)) ==
                        *sha256,
                "Plugin quarantine receipt does not match staged archive"
            );
            self.stage_bytes(
                repository,
                branch,
                &format!("plugins/quarantine/{sha256}.zip"),
                archive.payload.clone(),
            )
            .await?;
        }
        for record in state.ontologies.values() {
            if record.files.is_empty() {
                continue;
            }
            crate::domain::gol::validate_files(&record.files)?;
            ensure!(
                record
                    .paths
                    .iter()
                    .map(String::as_str)
                    .eq(record.files.iter().map(|file| file.path.as_str())),
                "GOL source catalog does not match staged files"
            );
            ensure!(
                record.source_digest ==
                    crate::domain::gol::source_digest(&record.files)?,
                "GOL source digest does not match staged files"
            );
            for file in &record.files {
                self.stage_bytes(
                    repository,
                    branch,
                    &source_path(
                        &record.ontology_id,
                        &record.source_digest,
                        &file.path,
                    ),
                    file.text.as_bytes().to_vec(),
                )
                .await?;
            }
        }
        self.stage_artifact(
            repository,
            branch,
            PIPELINE_STATE_PATH,
            &PipelineStateRef {
                model_profile_revision: &state.model_profile_revision,
                model_profile: &state.model_profile,
                sources: &state.sources,
                analytic_artifacts: &state.analytic_artifacts,
                pipelines: &state.pipelines,
                bindings: &state.bindings,
                capability_activations: &state.capability_activations,
                plugin_archives: &state.plugin_archives,
            },
        )
        .await?;
        self.stage_artifact(
            repository,
            branch,
            ONTOLOGY_STATE_PATH,
            &OntologyStateRef {
                ontologies: &state.ontologies,
            },
        )
        .await?;
        // Every writer changes the same witness, including disjoint
        // pipeline/source edits. lakeFS therefore detects a concurrent
        // tenant write during its three-way merge.
        self.stage_artifact(
            repository,
            branch,
            WRITE_WITNESS_PATH,
            &json!({"base":expected,"write":branch}),
        )
        .await?;
        let url = self.url(&format!(
            "repositories/{repository}/branches/{branch}/commits"
        ));
        let body = json!({"message":message,"metadata":{"author":author,"tenant_digest":repository}});
        let request = self.http.post(url).json(&body);
        let response = self.authorize(request).send().await?;
        ensure!(
            response.status() == StatusCode::CREATED,
            "lakeFS private commit failed"
        );
        let private = response.json::<LakeFsRef>().await?.id;
        ensure!(
            valid_revision(&private),
            "lakeFS returned invalid commit ID"
        );
        ensure!(
            self.branch_head(repository).await? == expected,
            "registry revision changed"
        );
        let url = self.url(&format!(
            "repositories/{repository}/refs/{private}/merge/{}",
            self.config.branch
        ));
        let body = json!({"message":message,"metadata":{"author":author},"squash_merge":true});
        let request = self.http.post(url).json(&body);
        let response = self.authorize(request).send().await?;
        if matches!(
            response.status(),
            StatusCode::CONFLICT | StatusCode::PRECONDITION_FAILED
        ) {
            bail!("registry revision changed");
        }
        ensure!(
            response.status() == StatusCode::OK,
            "lakeFS private merge failed"
        );
        let revision = response.json::<LakeFsMerge>().await?.reference;
        ensure!(
            valid_revision(&revision),
            "lakeFS returned invalid merge reference"
        );
        Ok(revision)
    }

    async fn discard_write_branch(
        &self,
        repository: &str,
        branch: &str,
    ) -> Result<()> {
        let response =
            self.authorize(self.http.delete(self.url(&format!(
                "repositories/{repository}/branches/{branch}"
            ))))
            .timeout(Duration::from_secs(5))
            .send()
            .await?;
        ensure!(
            response.status().is_success() ||
                response.status() == StatusCode::NOT_FOUND,
            "lakeFS private branch cleanup failed"
        );
        Ok(())
    }

    async fn stage_artifact<T: Serialize + ?Sized>(
        &self,
        repository: &str,
        branch: &str,
        path: &str,
        value: &T,
    ) -> Result<()> {
        let payload = serde_json::to_vec(value)?;
        ensure!(
            payload.len() <= MAX_STATE_BYTES,
            "registry state exceeds safety limit"
        );
        self.stage_bytes(repository, branch, path, payload).await
    }

    async fn stage_bytes(
        &self,
        repository: &str,
        branch: &str,
        path: &str,
        payload: Vec<u8>,
    ) -> Result<()> {
        let upload = self
            .authorize(self.http.post(self.url(&format!(
                "repositories/{repository}/branches/{branch}/objects"
            ))))
            .query(&[("path", path)])
            .header(reqwest::header::CONTENT_TYPE, "application/octet-stream")
            .body(payload)
            .send()
            .await?;
        ensure!(
            upload.status().is_success(),
            "lakeFS artifact staging failed"
        );
        Ok(())
    }
}

impl S3TenantDirectory {
    /// Builds a path-style S3 client scoped to the Registry namespace.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid endpoint, region, credentials, or S3
    /// namespace. The namespace must identify a valid bucket and a
    /// well-formed prefix.
    pub fn new(config: S3Config, storage_namespace: &str) -> Result<Self> {
        let S3Config {
            endpoint: endpoint_value,
            region,
            access_key,
            secret_key,
        } = config;
        let endpoint = reqwest::Url::parse(&endpoint_value)?;
        ensure!(
            matches!(endpoint.scheme(), "http" | "https") &&
                endpoint.host_str().is_some() &&
                endpoint.username().is_empty() &&
                endpoint.password().is_none() &&
                matches!(endpoint.path(), "" | "/") &&
                endpoint.query().is_none() &&
                endpoint.fragment().is_none(),
            "invalid S3 endpoint"
        );
        ensure!(
            !region.is_empty() &&
                region.len() <= 64 &&
                region.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
                }),
            "invalid S3 region"
        );
        ensure!(
            !access_key.is_empty() && access_key.len() <= 256,
            "invalid S3 access key"
        );
        ensure!(
            !secret_key.expose_secret().is_empty(),
            "invalid S3 secret key"
        );
        let namespace = storage_namespace
            .strip_prefix("s3://")
            .context("invalid S3 storage namespace")?;
        let (bucket, prefix) = namespace
            .split_once('/')
            .context("S3 storage namespace requires a prefix")?;
        ensure!(valid_bucket(bucket), "invalid S3 bucket");
        ensure!(
            prefix.is_empty() ||
                (prefix.ends_with('/') &&
                    !prefix.starts_with('/') &&
                    !prefix.contains("..") &&
                    !prefix.contains("//") &&
                    prefix.bytes().all(|byte| {
                        byte.is_ascii_alphanumeric() ||
                            matches!(byte, b'/' | b'_' | b'-' | b'.')
                    })),
            "invalid S3 namespace prefix"
        );
        let credentials = Credentials::new(
            access_key,
            secret_key.expose_secret(),
            None,
            None,
            "registry-static",
        );
        let client = S3Client::from_conf(
            aws_sdk_s3::config::Builder::new()
                .behavior_version_latest()
                .endpoint_url(endpoint_value)
                .region(Region::new(region))
                .credentials_provider(credentials)
                .force_path_style(true)
                .build(),
        );
        Ok(Self {
            client,
            bucket: bucket.to_owned(),
            prefix: prefix.to_owned(),
        })
    }

    fn key(&self, relative: &str) -> Result<String> {
        ensure!(
            !relative.is_empty() &&
                !relative.starts_with('/') &&
                !relative.contains(".."),
            "invalid Registry S3 key"
        );
        Ok(format!("{}{relative}", self.prefix))
    }

    async fn read(&self, relative: &str) -> Result<Option<Vec<u8>>> {
        let result = self
            .client
            .get_object()
            .bucket(&self.bucket)
            .key(self.key(relative)?)
            .send()
            .await;
        let output = match result {
            Ok(output) => output,
            Err(error)
                if error
                    .as_service_error()
                    .is_some_and(|service| service.is_no_such_key()) =>
            {
                return Ok(None);
            },
            Err(error) => {
                return Err(error).context("S3 tenant marker read failed");
            },
        };
        ensure!(
            output
                .content_length()
                .is_some_and(|length| (0..=4096).contains(&length)),
            "S3 tenant marker exceeds safety limit"
        );
        let bytes = output
            .body
            .collect()
            .await
            .context("S3 tenant marker body failed")?
            .into_bytes();
        Ok(Some(bytes.to_vec()))
    }

    async fn write(&self, relative: &str, payload: Vec<u8>) -> Result<()> {
        self.client
            .put_object()
            .bucket(&self.bucket)
            .key(self.key(relative)?)
            .content_type("application/json")
            .body(ByteStream::from(payload))
            .send()
            .await
            .context("S3 tenant marker write failed")?;
        Ok(())
    }

    pub(super) async fn purge_model_staging(
        client: &S3Client,
        bucket: &str,
        tenant: &str,
    ) -> Result<()> {
        ensure!(valid_tenant(tenant), "Invalid model tenant");
        let directory = Self {
            client: client.clone(),
            bucket: bucket.to_owned(),
            prefix: "staging/tenants/".to_owned(),
        };
        directory.purge_prefix(&format!("{tenant}/")).await
    }

    async fn purge_prefix(&self, relative_prefix: &str) -> Result<()> {
        let prefix = self.key(relative_prefix)?;
        loop {
            let listed = self
                .client
                .list_objects_v2()
                .bucket(&self.bucket)
                .prefix(&prefix)
                .max_keys(1000)
                .send()
                .await
                .context("S3 tenant object listing failed")?;
            if listed.contents().is_empty() {
                return Ok(());
            }
            let objects = listed
                .contents()
                .iter()
                .map(|object| {
                    let key = object
                        .key()
                        .context("S3 returned an object without a key")?;
                    ensure!(
                        key.starts_with(&prefix),
                        "Unexpected S3 object outside deletion scope"
                    );
                    ObjectIdentifier::builder()
                        .key(key)
                        .build()
                        .context("invalid S3 deletion key")
                })
                .collect::<Result<Vec<_>>>()?;
            let delete = Delete::builder()
                .set_objects(Some(objects))
                .quiet(true)
                .build()
                .context("invalid S3 deletion batch")?;
            let deleted = self
                .client
                .delete_objects()
                .bucket(&self.bucket)
                .delete(delete)
                .send()
                .await
                .context("S3 tenant object purge failed")?;
            ensure!(
                deleted.errors().is_empty(),
                "S3 tenant object purge failed"
            );
        }
    }
}

#[async_trait]
impl RevisionStore for LakeFsStore {
    async fn has_platform_models(&self) -> Result<bool> {
        Ok(self.marker(PLATFORM_MODELS).await?.is_some())
    }

    async fn platform_models(
        &self,
        revision: Option<&str>,
    ) -> Result<Snapshot> {
        self.load_scope(PLATFORM_MODELS, revision).await
    }

    async fn ensure_platform_models(&self) -> Result<()> {
        self.ensure_tenant_scope(PLATFORM_MODELS).await?;
        Ok(())
    }

    async fn commit_platform_models(
        &self,
        expected: &str,
        state: &TenantState,
        author: &str,
    ) -> Result<String> {
        self.commit_scope(
            PLATFORM_MODELS,
            expected,
            state,
            author,
            "Update platform model profile",
        )
        .await
    }

    async fn list_tenants(
        &self,
        limit: u32,
        page_token: Option<&str>,
    ) -> Result<TenantPage> {
        validate_discovery_page(limit, page_token)?;
        let directory = &self.directory;
        let listed = directory
            .client
            .list_objects_v2()
            .bucket(&directory.bucket)
            .prefix(&directory.prefix)
            .delimiter("/")
            .max_keys(i32::try_from(limit)?)
            .set_continuation_token(page_token.map(str::to_owned))
            .send()
            .await
            .context("S3 tenant discovery failed")?;
        let mut tenant_ids =
            Vec::with_capacity(listed.common_prefixes().len());
        for item in listed.common_prefixes() {
            let tenant = item
                .prefix()
                .and_then(|prefix| prefix.strip_prefix(&directory.prefix))
                .and_then(|relative| relative.strip_suffix('/'))
                .filter(|tenant| storage_scope(tenant))
                .context("S3 returned invalid tenant discovery prefix")?;
            if tenant != PLATFORM_MODELS &&
                self.marker(tenant).await?.is_some()
            {
                tenant_ids.push(tenant.to_owned());
            }
        }
        let next_page_token = if listed.is_truncated() == Some(true) {
            let token = listed
                .next_continuation_token()
                .context("S3 tenant discovery cursor missing")?;
            validate_discovery_page(limit, Some(token))?;
            ensure!(
                Some(token) != page_token,
                "S3 tenant discovery cursor repeated"
            );
            Some(token.to_owned())
        } else {
            None
        };
        tracing::debug!(
            tenants = tenant_ids.len(),
            has_more = next_page_token.is_some(),
            "registry_tenant_discovery_page"
        );
        Ok(TenantPage {
            tenant_ids,
            next_page_token,
        })
    }

    async fn tenant_exists(&self, tenant_id: &str) -> Result<bool> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        Ok(self.marker(tenant_id).await?.is_some())
    }

    async fn ensure_tenant(&self, tenant_id: &str) -> Result<TenantSnapshot> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        self.ensure_tenant_scope(tenant_id).await
    }

    async fn delete_tenant(&self, tenant_id: &str) -> Result<()> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        let _guard = self.tenant_lock(tenant_id).await?;
        let marker = self.require_tenant(tenant_id).await?;
        self.delete_repository(&marker.repository).await?;
        self.directory
            .purge_prefix(&format!("{tenant_id}/"))
            .await?;
        self.tenant_cache.invalidate(tenant_id).await;
        tracing::warn!(tenant_id, "registry_tenant_gdpr_purged");
        Ok(())
    }

    async fn load(
        &self,
        tenant_id: &str,
        revision_id: Option<&str>,
    ) -> Result<Snapshot> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        self.load_scope(tenant_id, revision_id).await
    }

    async fn load_gol_sources(
        &self,
        tenant_id: &str,
        revision_id: &str,
        ontology_id: &str,
    ) -> Result<Vec<crate::domain::gol::GolFile>> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        ensure!(valid_revision(revision_id), "invalid source revision");
        ontology_id.parse::<galadril_ontology::OntologyId>()?;
        let repository = self.require_tenant(tenant_id).await?.repository;
        self.read_gol_sources(&repository, revision_id, ontology_id)
            .await
    }

    async fn commit(
        &self,
        tenant_id: &str,
        expected_revision_id: &str,
        state: &TenantState,
        author: &str,
        message: &str,
    ) -> Result<String> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        self.commit_scope(
            tenant_id,
            expected_revision_id,
            state,
            author,
            message,
        )
        .await
    }
}

fn source_path(ontology: &str, digest: &str, path: &str) -> String {
    format!(
        "gol/sources/{:x}/{digest}/{path}",
        Sha256::digest(ontology.as_bytes())
    )
}

fn valid_source_digest(digest: &str) -> bool {
    digest.len() == 64 &&
        digest.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

/// Reports whether a lakeFS-managed branch or repository prefix is valid.
pub fn valid_segment(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 63 &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-'
        })
}

fn valid_bucket(value: &str) -> bool {
    value.len() >= 3 &&
        value.len() <= 63 &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() ||
                byte.is_ascii_digit() ||
                matches!(byte, b'.' | b'-')
        }) &&
        !value.starts_with('.') &&
        !value.starts_with('-') &&
        !value.ends_with('.') &&
        !value.ends_with('-') &&
        !value.contains("..")
}

#[cfg(test)]
#[path = "../../tests/unit/lakefs.rs"]
mod tests;
