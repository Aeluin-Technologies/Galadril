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

use crate::state::{
    GolBindingRecord, GolSourceRecord, PipelineRecord, TenantState,
};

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

#[derive(Debug)]
/// Tenant state reconstructed from one immutable lakeFS revision.
pub struct Snapshot {
    /// Opaque immutable lakeFS commit ID.
    pub revision_id: String,
    /// Deserialized tenant artifact at the commit.
    pub state: TenantState,
}

#[derive(Debug)]
/// Minimal tenant projection that never exposes repositories or object paths.
pub struct TenantSnapshot {
    /// Immutable current branch head.
    pub revision_id: String,
}

#[derive(Debug)]
/// Bounded discovery projection without repository or object locations.
pub struct TenantPage {
    /// Initialized tenant identities suitable for runtime artifact reads.
    pub tenant_ids: Vec<String>,
    /// Opaque cursor that does not expose repository or object locations.
    pub next_page_token: Option<String>,
}

pub(crate) fn validate_discovery_page(
    limit: u32,
    token: Option<&str>,
) -> Result<()> {
    ensure!((1..=100).contains(&limit), "invalid tenant discovery limit");
    ensure!(
        token.is_none_or(|value| !value.is_empty() &&
            value.len() <= 4096 &&
            value.bytes().all(|byte| byte.is_ascii_graphic())),
        "invalid tenant discovery cursor"
    );
    Ok(())
}

#[async_trait]
/// Versioned storage contract kept below all domain semantics.
pub trait RevisionStore: Send + Sync {
    /// Enumerates initialized tenants within this Registry's storage
    /// namespace.
    async fn list_tenants(
        &self,
        limit: u32,
        page_token: Option<&str>,
    ) -> Result<TenantPage>;

    /// Verifies that the tenant marker physically exists in S3.
    async fn tenant_exists(&self, tenant_id: &str) -> Result<bool>;

    /// Idempotently creates the tenant marker and lakeFS repository.
    async fn ensure_tenant(&self, tenant_id: &str) -> Result<TenantSnapshot>;

    /// Irreversibly removes the tenant repository and its physical S3 data.
    async fn delete_tenant(&self, tenant_id: &str) -> Result<()>;

    /// Loads catalog metadata at an immutable revision without opening `.gol`
    /// objects.
    async fn load(
        &self,
        tenant_id: &str,
        revision_id: Option<&str>,
    ) -> Result<Snapshot>;

    /// Opens the matching source record at one immutable tenant revision.
    /// Callers must admit disclosure for the package before opening it.
    ///
    /// # Errors
    /// Returns an error when the revision or package is unavailable, the
    /// record is fenced for deletion, or its source fails validation.
    async fn load_gol_sources(
        &self,
        tenant_id: &str,
        revision_id: &str,
        ontology_id: &str,
    ) -> Result<Vec<crate::gol::GolFile>> {
        let mut snapshot = self.load(tenant_id, Some(revision_id)).await?;
        let record = snapshot
            .state
            .ontologies
            .remove(ontology_id)
            .filter(|record| {
                record.ontology_id == ontology_id &&
                    record.deletion_base.is_none()
            })
            .context("ontology unavailable")?;
        crate::gol::validate_files(&record.files)?;
        Ok(record.files)
    }

    /// Atomically commits validated state when the expected head still
    /// matches.
    async fn commit(
        &self,
        tenant_id: &str,
        expected_revision_id: &str,
        state: &TenantState,
        author: &str,
        message: &str,
    ) -> Result<String>;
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
    #[serde(default)]
    pipelines: BTreeMap<String, PipelineRecord>,
    #[serde(default)]
    bindings: BTreeMap<String, GolBindingRecord>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    capability_activations: crate::capability_service::CapabilityActivations,
}

#[derive(Serialize)]
struct PipelineStateRef<'a> {
    pipelines: &'a BTreeMap<String, PipelineRecord>,
    bindings: &'a BTreeMap<String, GolBindingRecord>,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    capability_activations:
        &'a crate::capability_service::CapabilityActivations,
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
        let digest = Sha256::digest(tenant_id.as_bytes());
        Ok(format!("{}-{:x}", self.config.repository_prefix, digest)
            .chars()
            .take(63)
            .collect())
    }

    fn namespace_for_tenant(&self, tenant_id: &str) -> Result<String> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        Ok(format!(
            "{}{tenant_id}/_lakefs/",
            self.config.storage_namespace
        ))
    }

    fn marker_key(&self, tenant_id: &str) -> Result<String> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        Ok(format!("{tenant_id}/_registry/tenant.json"))
    }

    async fn marker(&self, tenant_id: &str) -> Result<Option<TenantMarker>> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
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
                    self.repository_for_tenant(tenant_id)?,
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
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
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

    async fn ensure_repository(&self, tenant_id: &str) -> Result<String> {
        let repository = self.repository_for_tenant(tenant_id)?;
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
                .map(|path| crate::gol::GolFile {
                    path: path.clone(),
                    text: String::new(),
                })
                .collect::<Vec<_>>();
            crate::gol::validate_files(&paths)?;
        }
        Ok(TenantState {
            pipelines: pipeline.pipelines,
            ontologies: ontology.ontologies,
            bindings: pipeline.bindings,
            capability_activations: pipeline.capability_activations,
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
    ) -> Result<Vec<crate::gol::GolFile>> {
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
            .map(|path| crate::gol::GolFile {
                path: path.clone(),
                text: String::new(),
            })
            .collect::<Vec<_>>();
        crate::gol::validate_files(&files)?;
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
        crate::gol::validate_files(&files)?;
        ensure!(
            crate::gol::source_digest(&files)? == record.source_digest,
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
        for record in state.ontologies.values() {
            if record.files.is_empty() {
                continue;
            }
            crate::gol::validate_files(&record.files)?;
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
                    crate::gol::source_digest(&record.files)?,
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
                pipelines: &state.pipelines,
                bindings: &state.bindings,
                capability_activations: &state.capability_activations,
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
                .filter(|tenant| valid_tenant(tenant))
                .context("S3 returned invalid tenant discovery prefix")?;
            if self.marker(tenant).await?.is_some() {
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
        if let Some(value) = revision_id {
            ensure!(valid_revision(value), "invalid revision ID");
        }
        let repository = self.require_tenant(tenant_id).await?.repository;
        let revision = match revision_id {
            Some(value) => value.to_owned(),
            None => self.branch_head(&repository).await?,
        };
        let state = self.read_state(&repository, &revision).await?;
        Ok(Snapshot {
            revision_id: revision,
            state,
        })
    }

    async fn load_gol_sources(
        &self,
        tenant_id: &str,
        revision_id: &str,
        ontology_id: &str,
    ) -> Result<Vec<crate::gol::GolFile>> {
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

/// Reports whether a tenant identity is safe for server-side resolution.
pub fn valid_tenant(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 64 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')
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

/// Reports whether a caller-supplied opaque revision ID has a safe shape.
pub fn valid_revision(value: &str) -> bool {
    value.len() >= 20 &&
        value.len() <= 128 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')
        })
}

#[cfg(test)]
mod tests {
    use anyhow::Context;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::{TcpListener, TcpStream};
    use tokio::sync::oneshot;
    use tokio::task::JoinHandle;

    use super::*;

    const HEAD: &str = "aaaaaaaaaaaaaaaaaaaa";
    const NEXT: &str = "bbbbbbbbbbbbbbbbbbbb";

    struct MockResponse {
        status: &'static str,
        body: String,
    }

    fn response(
        status: &'static str,
        body: impl Into<String>,
    ) -> MockResponse {
        MockResponse {
            status,
            body: body.into(),
        }
    }

    fn branch_response(head: &str) -> MockResponse {
        response("200 OK", format!(r#"{{"id":"main","commit_id":"{head}"}}"#))
    }

    async fn mock_lakefs(
        responses: Vec<MockResponse>,
    ) -> Result<(String, JoinHandle<Result<Vec<String>>>)> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let address = listener.local_addr()?;
        let handle = tokio::spawn(async move {
            let mut requests = Vec::with_capacity(responses.len());
            for response in responses {
                let (mut stream, _) = listener.accept().await?;
                requests.push(read_request(&mut stream).await?);
                send_response(&mut stream, response).await?;
            }
            Ok(requests)
        });
        Ok((format!("http://{address}"), handle))
    }

    async fn send_response(
        stream: &mut TcpStream,
        response: MockResponse,
    ) -> Result<()> {
        let message = format!(
            "HTTP/1.1 {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            response.status,
            response.body.len(),
            response.body
        );
        stream.write_all(message.as_bytes()).await?;
        stream.shutdown().await?;
        Ok(())
    }

    async fn read_request(stream: &mut TcpStream) -> Result<String> {
        let mut request = Vec::with_capacity(4096);
        let mut chunk = [0_u8; 4096];
        loop {
            let read = stream.read(&mut chunk).await?;
            ensure!(read != 0, "mock request ended before headers");
            request.extend_from_slice(
                chunk.get(..read).context("invalid mock read length")?,
            );
            let Some(header_end) = request
                .windows(4)
                .position(|window| window == b"\r\n\r\n")
                .map(|position| position + 4)
            else {
                continue;
            };
            let headers = std::str::from_utf8(
                request
                    .get(..header_end)
                    .context("invalid mock header length")?,
            )?;
            let content_length = headers
                .lines()
                .find_map(|line| {
                    line.to_ascii_lowercase()
                        .strip_prefix("content-length:")
                        .map(str::trim)
                        .and_then(|value| value.parse::<usize>().ok())
                })
                .unwrap_or_default();
            if request.len() >= header_end + content_length {
                return String::from_utf8(request).map_err(Into::into);
            }
        }
    }

    fn config(endpoint: &str) -> LakeFsConfig {
        LakeFsConfig {
            endpoint: endpoint.to_owned(),
            access_key: "registry".to_owned(),
            secret_key: SecretString::from("secret"),
            repository_prefix: "galadril".to_owned(),
            storage_namespace: "s3://lake/".to_owned(),
            branch: "main".to_owned(),
        }
    }

    fn s3_config(endpoint: &str) -> S3Config {
        S3Config {
            endpoint: endpoint.to_owned(),
            region: "us-east-1".to_owned(),
            access_key: "minio".to_owned(),
            secret_key: SecretString::from("secret"),
        }
    }

    fn tenant_marker(tenant_id: &str) -> String {
        let repository =
            format!("galadril-{:x}", Sha256::digest(tenant_id.as_bytes()))
                .chars()
                .take(63)
                .collect::<String>();
        json!({
            "version": TENANT_MARKER_VERSION,
            "tenant_id": tenant_id,
            "repository": repository,
        })
        .to_string()
    }

    fn s3_missing() -> MockResponse {
        response(
            "404 Not Found",
            "<Error><Code>NoSuchKey</Code><Message>missing</Message></Error>",
        )
    }

    #[tokio::test]
    async fn discovery_pages_only_initialized_tenants_inside_registry_namespace()
    -> Result<()> {
        let listing = "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><IsTruncated>true</IsTruncated><NextContinuationToken>opaque-next</NextContinuationToken><CommonPrefixes><Prefix>registry/tenant_a/</Prefix></CommonPrefixes><CommonPrefixes><Prefix>registry/uninitialized/</Prefix></CommonPrefixes></ListBucketResult>";
        let (endpoint, handle) = mock_lakefs(vec![
            response("200 OK", listing),
            response("200 OK", tenant_marker("tenant_a")),
            s3_missing(),
            response("200 OK", "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><IsTruncated>false</IsTruncated><CommonPrefixes><Prefix>registry/tenant_b/</Prefix></CommonPrefixes></ListBucketResult>"),
            response("200 OK", tenant_marker("tenant_b")),
        ]).await?;
        let mut settings = config("http://127.0.0.1:1");
        settings.storage_namespace = "s3://lake/registry/".to_owned();
        let store = LakeFsStore::new(settings, s3_config(&endpoint))?;
        let first = store.list_tenants(100, None).await?;
        assert_eq!(first.tenant_ids, ["tenant_a"]);
        assert_eq!(first.next_page_token.as_deref(), Some("opaque-next"));
        let second = store
            .list_tenants(100, first.next_page_token.as_deref())
            .await?;
        assert_eq!(second.tenant_ids, ["tenant_b"]);
        assert!(second.next_page_token.is_none());
        let requests = handle.await??;
        assert!(
            requests
                .first()
                .context("first page")?
                .contains("prefix=registry%2F")
        );
        assert!(
            requests
                .get(3)
                .context("next page")?
                .contains("continuation-token=opaque-next")
        );
        assert!(requests.iter().all(|request| request.starts_with("GET ")));
        Ok(())
    }

    #[tokio::test]
    async fn discovery_rejects_foreign_prefixes_and_invalid_bounds()
    -> Result<()> {
        let (endpoint, handle) = mock_lakefs(vec![response("200 OK", "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><IsTruncated>false</IsTruncated><CommonPrefixes><Prefix>foreign/tenant_a/</Prefix></CommonPrefixes></ListBucketResult>")]).await?;
        let mut settings = config("http://127.0.0.1:1");
        settings.storage_namespace = "s3://lake/registry/".to_owned();
        let store = LakeFsStore::new(settings, s3_config(&endpoint))?;
        assert!(store.list_tenants(0, None).await.is_err());
        assert!(store.list_tenants(101, None).await.is_err());
        assert!(
            store
                .list_tenants(100, Some(&"a".repeat(4097)))
                .await
                .is_err()
        );
        assert!(store.list_tenants(100, None).await.is_err());
        assert_eq!(handle.await??.len(), 1);
        Ok(())
    }

    #[test]
    fn repository_resolution_is_server_owned_and_non_reversible() -> Result<()>
    {
        let store = LakeFsStore::new(
            config("http://lakefs:8000"),
            s3_config("http://minio:9000"),
        )?;
        let repository = store.repository_for_tenant("tenant_a")?;
        assert!(repository.starts_with("galadril-"));
        assert!(!repository.contains("tenant_a"));
        assert!(store.repository_for_tenant("../tenant_b").is_err());
        assert!(valid_tenant("tenant-1"));
        assert!(!valid_tenant(""));
        assert!(!valid_tenant(&"a".repeat(65)));
        assert!(valid_segment("registry-1"));
        assert!(!valid_segment("Registry"));
        assert!(valid_revision(HEAD));
        assert!(!valid_revision("short"));
        Ok(())
    }

    #[test]
    fn configuration_rejects_unsafe_storage_coordinates() {
        assert!(
            LakeFsStore::new(
                config("ftp://lakefs:8000"),
                s3_config("http://minio:9000")
            )
            .is_err()
        );
        assert!(
            LakeFsStore::new(
                config("http://user@lakefs:8000"),
                s3_config("http://minio:9000")
            )
            .is_err()
        );

        let mut invalid_prefix = config("http://lakefs:8000");
        invalid_prefix.repository_prefix = "Registry".to_owned();
        assert!(
            LakeFsStore::new(invalid_prefix, s3_config("http://minio:9000"))
                .is_err()
        );

        let mut invalid_branch = config("http://lakefs:8000");
        invalid_branch.branch = "feature/x".to_owned();
        assert!(
            LakeFsStore::new(invalid_branch, s3_config("http://minio:9000"))
                .is_err()
        );

        let mut invalid_namespace = config("http://lakefs:8000");
        invalid_namespace.storage_namespace = "s3://lake".to_owned();
        assert!(
            LakeFsStore::new(
                invalid_namespace,
                s3_config("http://minio:9000")
            )
            .is_err()
        );

        let invalid_s3 = s3_config("ftp://minio:9000");
        assert!(
            LakeFsStore::new(config("http://lakefs:8000"), invalid_s3)
                .is_err()
        );
    }

    #[tokio::test]
    async fn ensure_tenant_provisions_repository_and_physical_s3_marker()
    -> Result<()> {
        let (endpoint, handle) = mock_lakefs(vec![
            response("404 Not Found", "{}"),
            response("201 Created", "{}"),
            branch_response(HEAD),
        ])
        .await?;
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![s3_missing(), response("200 OK", "")]).await?;
        let store =
            LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

        let snapshot = store.ensure_tenant("tenant_a").await?;

        assert_eq!(snapshot.revision_id, HEAD);
        let requests = handle.await??;
        let create = requests
            .get(1)
            .context("repository creation request missing")?;
        assert!(create.starts_with("POST /api/v1/repositories "));
        assert!(create.contains("s3://lake/tenant_a/_lakefs/"));
        assert!(create.to_ascii_lowercase().contains("authorization: basic"));
        let s3_requests = s3_handle.await??;
        assert!(
            s3_requests
                .first()
                .context("marker lookup missing")?
                .starts_with("GET /lake/tenant_a/_registry/tenant.json")
        );
        let marker_write =
            s3_requests.get(1).context("marker write missing")?;
        assert!(
            marker_write
                .starts_with("PUT /lake/tenant_a/_registry/tenant.json")
        );
        assert!(marker_write.contains("tenant_a"));
        Ok(())
    }

    #[tokio::test]
    async fn load_reads_a_pinned_immutable_state() -> Result<()> {
        let pipeline = serde_json::to_string(&PipelineState::default())?;
        let ontology = serde_json::to_string(&OntologyState::default())?;
        let (endpoint, handle) = mock_lakefs(vec![
            response("200 OK", pipeline),
            response("200 OK", ontology),
        ])
        .await?;
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
                .await?;
        let store =
            LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

        let snapshot = store.load("tenant_a", Some(HEAD)).await?;

        assert_eq!(snapshot.revision_id, HEAD);
        let requests = handle.await??;
        assert_eq!(requests.len(), 2);
        assert!(requests.first().context("state request missing")?.contains(
            &format!("/refs/{HEAD}/objects?path=pipeline%2Fstate.json")
        ));
        assert!(
            requests
                .get(1)
                .context("ontology request missing")?
                .contains(&format!(
                    "/refs/{HEAD}/objects?path=gol%2Fsources.json"
                ))
        );
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn read_and_delete_fail_closed_for_unknown_tenants() -> Result<()> {
        let (s3_endpoint, s3_handle) = mock_lakefs(vec![s3_missing()]).await?;
        let store = LakeFsStore::new(
            config("http://127.0.0.1:1"),
            s3_config(&s3_endpoint),
        )?;

        assert!(store.load("tenant_a", None).await.is_err());
        assert!(store.delete_tenant("tenant_a").await.is_err());
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn tenant_validation_rejects_tampered_s3_markers() -> Result<()> {
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_b"))])
                .await?;
        let store = LakeFsStore::new(
            config("http://127.0.0.1:1"),
            s3_config(&s3_endpoint),
        )?;

        assert!(store.tenant_exists("tenant_a").await.is_err());
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn tenant_validation_caches_one_s3_marker_lookup() -> Result<()> {
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
                .await?;
        let store = LakeFsStore::new(
            config("http://127.0.0.1:1"),
            s3_config(&s3_endpoint),
        )?;

        assert!(store.tenant_exists("tenant_a").await?);
        assert!(store.tenant_exists("tenant_a").await?);
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn gdpr_delete_removes_lakefs_repository_and_physical_s3_data()
    -> Result<()> {
        let repository = format!("galadril-{:x}", Sha256::digest(b"tenant_a"))
            .chars()
            .take(63)
            .collect::<String>();
        let (endpoint, handle) =
            mock_lakefs(vec![response("204 No Content", "")]).await?;
        let listed = "<ListBucketResult><Name>lake</Name><Prefix>tenant_a/</Prefix><KeyCount>1</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated><Contents><Key>tenant_a/_lakefs/data/object</Key><Size>1</Size></Contents></ListBucketResult>".to_owned();
        let empty = "<ListBucketResult><Name>lake</Name><Prefix>tenant_a/</Prefix><KeyCount>0</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated></ListBucketResult>".to_owned();
        let (s3_endpoint, s3_handle) = mock_lakefs(vec![
            response("200 OK", tenant_marker("tenant_a")),
            response("200 OK", listed),
            response("200 OK", "<DeleteResult/>"),
            response("200 OK", empty),
        ])
        .await?;
        let store =
            LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

        store.delete_tenant("tenant_a").await?;

        let lakefs = handle.await??;
        assert!(
            lakefs
                .first()
                .context("repository purge missing")?
                .starts_with(&format!(
                    "DELETE /api/v1/repositories/{repository} "
                ))
        );
        let s3 = s3_handle.await??;
        assert!(
            s3.get(1)
                .context("object listing missing")?
                .contains("prefix=tenant_a%2F")
        );
        let object_purge = s3.get(2).context("object purge missing")?;
        assert!(object_purge.starts_with("POST /lake"));
        assert!(object_purge.contains("delete"));
        assert_eq!(s3.len(), 4);
        Ok(())
    }

    #[tokio::test]
    async fn commit_stages_state_and_returns_the_lakefs_commit_id()
    -> Result<()> {
        let (endpoint, handle) = mock_lakefs(vec![
            branch_response(HEAD),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", format!(r#"{{"id":"{NEXT}"}}"#)),
            branch_response(HEAD),
            response("200 OK", format!(r#"{{"reference":"{NEXT}"}}"#)),
            response("204 No Content", ""),
        ])
        .await?;
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
                .await?;
        let store =
            LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

        let revision = store
            .commit(
                "tenant_a",
                HEAD,
                &TenantState::default(),
                "author",
                "message",
            )
            .await?;

        assert_eq!(revision, NEXT);
        let requests = handle.await??;
        assert!(
            requests
                .get(2)
                .context("state upload missing")?
                .starts_with("POST /api/v1/repositories/")
        );
        assert!(
            requests
                .get(2)
                .context("pipeline upload missing")?
                .contains("path=pipeline%2Fstate.json")
        );
        assert!(
            requests
                .get(3)
                .context("ontology upload missing")?
                .contains("path=gol%2Fsources.json")
        );
        let commit = requests.get(5).context("commit request missing")?;
        assert!(
            commit.contains("/branches/registry-write-") &&
                commit.contains("/commits ")
        );
        assert!(
            requests
                .iter()
                .all(|request| !request.contains("/branches/main/objects"))
        );
        let witness = requests.get(4).context("write witness missing")?;
        assert!(witness.contains("path=_registry%2Fwrite.json"));
        let merge = requests.get(7).context("isolated merge missing")?;
        assert!(
            merge.contains(&format!("/refs/{NEXT}/merge/main")) &&
                !merge.contains("strategy")
        );
        assert!(
            requests
                .get(8)
                .context("branch cleanup missing")?
                .starts_with("DELETE ")
        );
        assert!(commit.contains(r#""tenant_digest":"galadril-"#));
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn replay_reads_the_committed_head_while_branch_cleanup_is_pending()
    -> Result<()> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let endpoint = format!("http://{}", listener.local_addr()?);
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
                .await?;
        let store =
            LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;
        let (cleanup_requested, wait_for_cleanup) = oneshot::channel();
        let (writer_cancelled, wait_for_cancellation) = oneshot::channel();

        let server = async {
            for response in [
                branch_response(HEAD),
                response("201 Created", "{}"),
                response("201 Created", "{}"),
                response("201 Created", "{}"),
                response("201 Created", "{}"),
                response("201 Created", format!(r#"{{"id":"{NEXT}"}}"#)),
                branch_response(HEAD),
                response("200 OK", format!(r#"{{"reference":"{NEXT}"}}"#)),
            ] {
                let (mut request, _) = listener.accept().await?;
                read_request(&mut request).await?;
                send_response(&mut request, response).await?;
            }
            let (mut cleanup, _) = listener.accept().await?;
            assert!(read_request(&mut cleanup).await?.starts_with("DELETE "));
            cleanup_requested.send(()).map_err(|()| {
                anyhow::anyhow!("writer ended before cleanup")
            })?;

            let (mut replay, _) = listener.accept().await?;
            let replay_request = read_request(&mut replay).await?;
            assert!(
                replay_request.starts_with("GET ") &&
                    replay_request.contains("/branches/main ")
            );
            send_response(&mut replay, branch_response(NEXT)).await?;
            wait_for_cancellation.await?;
            drop(cleanup);
            Ok::<_, anyhow::Error>(())
        };

        let requests = async {
            let state = TenantState::default();
            {
                let write =
                    store.commit("tenant_a", HEAD, &state, "author", "write");
                tokio::pin!(write);
                tokio::select! {
                    result = &mut write => bail!("writer returned before cleanup: {result:?}"),
                    result = wait_for_cleanup => result?,
                }

                let replay =
                    store.commit("tenant_a", HEAD, &state, "author", "replay");
                let error = tokio::select! {
                    result = &mut write => bail!("writer returned while cleanup waited: {result:?}"),
                    result = tokio::time::timeout(Duration::from_secs(2), replay) => {
                        result.context("cleanup prevented the replay from reading the new head")?
                    }
                };
                assert_eq!(
                    error.err().context("stale replay committed")?.to_string(),
                    "registry revision changed"
                );
            }
            writer_cancelled.send(()).map_err(|()| {
                anyhow::anyhow!("fixture closed before cancellation")
            })?;
            Ok::<_, anyhow::Error>(())
        };

        tokio::time::timeout(Duration::from_secs(8), async {
            tokio::try_join!(server, requests)
        })
        .await??;
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn commit_rejects_stale_heads_and_lakefs_conflicts() -> Result<()> {
        let (stale_endpoint, stale_handle) =
            mock_lakefs(vec![branch_response(NEXT)]).await?;
        let (stale_s3, stale_s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
                .await?;
        let stale_store =
            LakeFsStore::new(config(&stale_endpoint), s3_config(&stale_s3))?;
        assert!(
            stale_store
                .commit(
                    "tenant_a",
                    HEAD,
                    &TenantState::default(),
                    "author",
                    "message"
                )
                .await
                .is_err()
        );
        assert_eq!(stale_handle.await??.len(), 1);
        assert_eq!(stale_s3_handle.await??.len(), 1);

        let (conflict_endpoint, conflict_handle) = mock_lakefs(vec![
            branch_response(HEAD),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", format!(r#"{{"id":"{NEXT}"}}"#)),
            branch_response(HEAD),
            response("409 Conflict", "{}"),
            response("204 No Content", ""),
        ])
        .await?;
        let (conflict_s3, conflict_s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
                .await?;
        let conflict_store = LakeFsStore::new(
            config(&conflict_endpoint),
            s3_config(&conflict_s3),
        )?;
        assert!(
            conflict_store
                .commit(
                    "tenant_a",
                    HEAD,
                    &TenantState::default(),
                    "author",
                    "message"
                )
                .await
                .is_err()
        );
        assert_eq!(conflict_handle.await??.len(), 9);
        assert_eq!(conflict_s3_handle.await??.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn storage_errors_fail_closed() -> Result<()> {
        let store = LakeFsStore::new(
            config("http://127.0.0.1:1"),
            s3_config("http://127.0.0.1:1"),
        )?;
        assert!(store.load("../tenant", None).await.is_err());
        assert!(store.load("tenant", Some("short")).await.is_err());
        assert!(
            store
                .commit(
                    "tenant",
                    "short",
                    &TenantState::default(),
                    "author",
                    "message"
                )
                .await
                .is_err()
        );
        assert!(
            store
                .commit("tenant", HEAD, &TenantState::default(), "", "message")
                .await
                .is_err()
        );
        assert!(
            store
                .commit("tenant", HEAD, &TenantState::default(), "author", "")
                .await
                .is_err()
        );

        let (endpoint, handle) =
            mock_lakefs(vec![response("500 Internal Server Error", "{}")])
                .await?;
        let (s3_endpoint, s3_handle) =
            mock_lakefs(vec![response("200 OK", tenant_marker("tenant"))])
                .await?;
        assert!(
            LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?
                .load("tenant", None)
                .await
                .is_err()
        );
        assert_eq!(handle.await??.len(), 1);
        assert_eq!(s3_handle.await??.len(), 1);
        Ok(())
    }
}
