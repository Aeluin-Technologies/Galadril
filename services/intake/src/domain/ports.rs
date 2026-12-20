//! Boundary interfaces for dynamic external ingestion resources.

use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use async_trait::async_trait;
use bytes::Bytes;
use galadril_registry::source_schema::SourceSchema;

use crate::domain::models::FileEvent;

/// Kafka header carrying the trusted tenant capability.
pub const HEADER_TENANT_ID: &str = "galadril-tenant-id";
/// Kafka header carrying the immutable pipeline identifier.
pub const HEADER_PIPELINE_ID: &str = "galadril-pipeline-id";
/// Kafka header carrying the opaque immutable Registry revision.
pub const HEADER_PIPELINE_REVISION: &str = "galadril-pipeline-revision";

/// Rejects ambiguous tenant identifiers before touching a shared connection.
///
/// # Errors
///
/// Returns an error if the identifier is empty, exceeds 64 bytes, or contains
/// characters other than ASCII letters, digits, underscores, and hyphens.
pub fn validate_pipeline_tenant(tenant: &str) -> Result<()> {
    ensure!(
        !tenant.is_empty() &&
            tenant.len() <= 64 &&
            tenant.bytes().all(|b| b.is_ascii_alphanumeric() ||
                b == b'_' ||
                b == b'-'),
        "Invalid pipeline tenant"
    );
    Ok(())
}

fn validate_identity_segment(value: &str, label: &str) -> Result<()> {
    ensure!(
        !value.is_empty() &&
            value.len() <= 128 &&
            value.bytes().all(|byte| byte.is_ascii_alphanumeric() ||
                byte == b'_' ||
                byte == b'-'),
        "Invalid {label}"
    );
    Ok(())
}

/// Immutable execution identity selected from a trusted publication.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PipelineIdentity {
    /// Tenant capability used to read the published snapshot.
    tenant_id: String,
    /// Stable logical pipeline identifier.
    pipeline_id: String,
    /// Opaque immutable Registry revision identifier.
    revision_id: String,
}

impl PipelineIdentity {
    /// Validates all identity components before they cross a service boundary.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant, pipeline ID, or revision does not fit
    /// its namespace syntax and length limits.
    pub fn new(
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
    ) -> Result<Self> {
        validate_pipeline_tenant(tenant_id)?;
        validate_identity_segment(pipeline_id, "pipeline identifier")?;
        validate_identity_segment(revision_id, "pipeline revision")?;
        Ok(Self {
            tenant_id: tenant_id.to_owned(),
            pipeline_id: pipeline_id.to_owned(),
            revision_id: revision_id.to_owned(),
        })
    }

    /// Tenant namespace the runtime publication belongs to.
    pub fn tenant_id(&self) -> &str {
        &self.tenant_id
    }

    /// Stable logical pipeline identifier.
    pub fn pipeline_id(&self) -> &str {
        &self.pipeline_id
    }

    /// Immutable revision selected by the Registry runtime endpoint.
    pub fn revision_id(&self) -> &str {
        &self.revision_id
    }

    pub(crate) fn select(
        &self,
        publications: Vec<PublishedPipeline>,
    ) -> Result<PublishedPipeline> {
        ensure!(
            publications
                .iter()
                .all(|p| p.identity.tenant_id() == self.tenant_id()),
            "Foreign publication"
        );
        let mut candidates = publications
            .into_iter()
            .filter(|p| p.identity.pipeline_id() == self.pipeline_id());
        let target =
            candidates.next().context("Missing admitted deployment")?;
        ensure!(
            candidates.next().is_none() && &target.identity == self,
            "Ambiguous or stale deployment"
        );
        Ok(target)
    }

    /// Returns the canonical identity consumed by Vision command routing.
    pub fn execution_identity(&self) -> String {
        format!(
            "{}/{}/{}",
            self.tenant_id, self.pipeline_id, self.revision_id
        )
    }

    /// Borrows the fixed Kafka identity header set without cloning values.
    pub fn header_entries(&self) -> [(&'static str, &str); 3] {
        [
            (HEADER_TENANT_ID, self.tenant_id.as_str()),
            (HEADER_PIPELINE_ID, self.pipeline_id.as_str()),
            (HEADER_PIPELINE_REVISION, self.revision_id.as_str()),
        ]
    }
}

/// One published pipeline definition pinned to an immutable revision.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PublishedPipeline {
    /// Trusted publication coordinates.
    pub identity: PipelineIdentity,
    /// Serialized pipeline definition from the pinned commit.
    pub definition: String,
}

/// Published definitions are resolved exclusively within a trusted tenant.
#[async_trait]
pub trait PipelineCatalog: Send + Sync {
    /// Rejects malformed tenant identities before remote validation.
    ///
    /// # Errors
    ///
    /// Returns an error when the tenant identifier violates catalog admission
    /// requirements.
    fn authorize_tenant(&self, tenant_id: &str) -> Result<()>;

    /// Returns the complete set of immutable published JSON definitions,
    /// excluding deleted drafts. A partial set cannot establish a trusted
    /// routing decision.
    ///
    /// # Errors
    ///
    /// Returns an error when the catalogue cannot be loaded in full.
    async fn published(
        &self,
        tenant_id: &str,
    ) -> Result<Vec<PublishedPipeline>>;

    /// Resolve one immutable deployment for a trusted delivery permit.
    /// A bounded page may establish membership but cannot be used to infer
    /// a destination. Implementations must reject revisions outside the page.
    ///
    /// # Errors
    ///
    /// Rejects missing, stale or ambiguous publications.
    async fn pinned(
        &self,
        pin: &PipelineIdentity,
    ) -> Result<PublishedPipeline> {
        let publications = self.published(pin.tenant_id()).await?;
        pin.select(publications)
    }
}

/// Driving endpoint for underlying background consumers.
#[async_trait]
pub trait IngestionServicePort: Send + Sync {
    /// Ingests storage records into broker streams.
    async fn process(&self, event: FileEvent) -> Result<()>;
}

/// Exact Avro writer contract bound to a tenant's published source.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PublishedAvro {
    identity: SourceSchema,
    document: Arc<str>,
}

impl PublishedAvro {
    /// Validates the full Avro document supplied by the published Registry
    /// view.
    ///
    /// # Errors
    ///
    /// Rejects invalid Avro documents and a conflicting published identity.
    pub fn from_publication(
        identity: SourceSchema,
        document: String,
    ) -> Result<Self> {
        let (actual, _) = SourceSchema::compile_avro(&document)?;
        ensure!(
            actual == identity,
            "Published Avro document identity mismatch"
        );
        Ok(Self {
            identity,
            document: document.into(),
        })
    }

    /// Borrows the exact Avro document identity and its published digest.
    pub fn identity(&self) -> &SourceSchema {
        &self.identity
    }

    /// Borrows the self-contained Avro writer document.
    pub fn document(&self) -> &str {
        &self.document
    }
}

/// A deterministic payload error. Dependency errors must not carry this
/// marker.
#[derive(Debug)]
pub struct InvalidRecord;
impl std::fmt::Display for InvalidRecord {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("Invalid ingestion record")
    }
}
impl std::error::Error for InvalidRecord {}

/// Prepare the exact wire bytes of a complete object before any send.
#[async_trait]
pub trait EventProducer: Send + Sync {
    /// Resolve a mounted writer and encode one record without publishing.
    async fn encode(
        &self,
        topic: &str,
        schema_path: Option<&str>,
        key: &str,
        payload: &serde_json::Value,
        identity: &PipelineIdentity,
    ) -> Result<Vec<u8>>;

    /// Verify the immutable plugin writer and encode one record.
    async fn encode_versioned(
        &self,
        topic: &str,
        schema: &PublishedAvro,
        key: &str,
        payload: &serde_json::Value,
        identity: &PipelineIdentity,
    ) -> Result<Vec<u8>>;

    /// Send only the prepared frame under its admitted release identity.
    async fn deliver(
        &self,
        topic: &str,
        key: &str,
        encoded: &[u8],
        identity: &PipelineIdentity,
    ) -> Result<()>;
}

/// Multi-tenant tenancy boundaries.
#[derive(Clone, PartialEq, Eq)]
pub struct AuthzHints {
    /// Associated namespace.
    pub tenant: Option<String>,
    /// Authorized readers.
    pub viewers: Vec<String>,
    /// Context resource identity.
    pub owner: Option<String>,
    /// Trusted service that established this metadata.
    pub source_principal: Option<String>,
    /// Scoped permission delegated to Intake.
    pub permission: Option<String>,
    /// Tenant-qualified resource bound by the delegation.
    pub resource: Option<String>,
    /// Signed authentication issuer recorded by Gateway.
    pub authentication_provenance: Option<String>,
    /// Stable scoped delegation identifier for cross-service lineage.
    pub delegation_id: Option<String>,
    /// Opaque Gateway capability required for trusted raw ingestion.
    pub gol_admission: Option<String>,
}

impl std::fmt::Debug for AuthzHints {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter
            .debug_struct("AuthzHints")
            .field("tenant", &self.tenant)
            .field("has_gol_admission", &self.gol_admission.is_some())
            .finish_non_exhaustive()
    }
}

impl AuthzHints {
    /// Validates the infrastructure-authenticated Gateway delegation.
    ///
    /// # Errors
    ///
    /// Returns an error if delegation or admission metadata is missing,
    /// malformed, or incompatible with the raw object and its tenant.
    pub fn require_trusted_ingestion(&self, object_key: &str) -> Result<&str> {
        let tenant = self
            .tenant
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .context("trusted authz tenant is required")?;
        self.owner
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .context("trusted authz owner is required")?;
        if self.source_principal.as_deref() != Some("service:gateway") {
            anyhow::bail!("object was not authorized by Gateway");
        }
        if self.permission.as_deref() != Some("ingest") {
            anyhow::bail!("object delegation does not permit ingestion");
        }
        let object_key = object_key.trim_start_matches('/');
        let resource_key = self
            .resource
            .as_deref()
            .and_then(|resource| resource.strip_prefix("raw:"));
        if resource_key != Some(object_key) {
            anyhow::bail!("object delegation resource mismatch");
        }
        self.authentication_provenance
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .context("authentication provenance is required")?;
        self.delegation_id
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .context("delegation identifier is required")?;
        let admission = self
            .gol_admission
            .as_deref()
            .context("GOL admission is required")?;
        if admission.is_empty() ||
            admission.len() > 4096 ||
            admission
                .chars()
                .any(|value| value.is_whitespace() || value.is_control())
        {
            anyhow::bail!("invalid GOL admission handle");
        }
        let path_tenant = object_key
            .split('/')
            .next()
            .context("object key is missing tenant prefix")?;
        if path_tenant != tenant {
            anyhow::bail!("object delegation tenant mismatch");
        }
        Ok(tenant)
    }
}

/// Gateway-authenticated facts obtained from one immutable object head.
pub struct ObjectMetadata {
    /// Digest supplied by Gateway during authenticated promotion.
    pub sha256: String,
    /// Exact byte length from the storage HEAD response.
    pub size: i64,
    /// Gateway authorization attached during raw object finalization.
    pub authorization: AuthzHints,
    /// Storage HTTP validator for the finalized object bytes.
    pub e_tag: String,
    /// Content type of the finalized object, when available.
    pub content_type: Option<String>,
}

impl ObjectMetadata {
    /// Binds event routing and lineage to the finalized object version.
    ///
    /// # Errors
    ///
    /// Rejects a missing storage validator or a conflicting reported version.
    pub fn bind_event(&self, event: &mut FileEvent) -> Result<()> {
        let actual = self.e_tag.trim_matches('"');
        let reported = event.e_tag.trim_matches('"');
        ensure!(
            !actual.is_empty() &&
                actual.len() <= 256 &&
                actual.bytes().all(|byte| {
                    byte.is_ascii_graphic() &&
                        !matches!(byte, b'"' | b',' | b'*')
                }) &&
                (reported.is_empty() || reported == actual),
            "Storage notification and finalized object versions disagree"
        );
        ensure!(
            (1..=32 * 1024 * 1024).contains(&self.size) &&
                self.sha256.len() == 64 &&
                self.sha256
                    .bytes()
                    .all(|b| matches!(b,b'0'..=b'9'|b'a'..=b'f')),
            "Missing admitted content identity"
        );
        event.size = self.size;
        event.e_tag.clone_from(&self.e_tag);
        event.content_type = self.content_type.clone().unwrap_or_default();
        Ok(())
    }
}

/// A late creation notification refers to an immutable key verified absent
/// from the configured, available bucket. Never use for an ambiguous lookup.
#[derive(Debug)]
pub struct RetiredObject;

impl std::fmt::Display for RetiredObject {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("Object no longer present")
    }
}

impl std::error::Error for RetiredObject {}

/// Driven port for remote binary interactions.
#[async_trait]
pub trait BlobStorage: Send + Sync {
    /// Reads the raw object bytes after admission; adapters must bound the
    /// payload size and require the exact validated ETag.
    async fn download_file(&self, key: &str, e_tag: &str) -> Result<Bytes>;

    /// Queries the finalized version, content type and Gateway authorization.
    async fn object_metadata(
        &self,
        bucket: &str,
        key: &str,
    ) -> Result<ObjectMetadata>;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trusted_ingestion_binds_tenant_resource_and_provenance() {
        let trusted = AuthzHints {
            tenant: Some("tenant-a".to_owned()),
            viewers: Vec::new(),
            owner: Some("user-a".to_owned()),
            source_principal: Some("service:gateway".to_owned()),
            permission: Some("ingest".to_owned()),
            resource: Some("raw:tenant-a/topic/object".to_owned()),
            authentication_provenance: Some(
                "https://issuer.example".to_owned(),
            ),
            delegation_id: Some("delegation-1".to_owned()),
            gol_admission: Some("admission-1".to_owned()),
        };
        assert_eq!(
            trusted
                .require_trusted_ingestion("tenant-a/topic/object")
                .ok(),
            Some("tenant-a")
        );

        assert_eq!(
            trusted
                .require_trusted_ingestion("//tenant-a/topic/object")
                .ok(),
            Some("tenant-a")
        );
        assert!(
            trusted
                .require_trusted_ingestion("tenant-a/topic/object-other")
                .is_err()
        );

        let mut missing_admission = trusted.clone();
        missing_admission.gol_admission = None;
        assert!(
            missing_admission
                .require_trusted_ingestion("tenant-a/topic/object")
                .is_err()
        );

        assert!(
            trusted
                .require_trusted_ingestion("tenant-b/topic/object")
                .is_err()
        );

        let mut missing_lineage = trusted;
        missing_lineage.delegation_id = None;
        assert!(
            missing_lineage
                .require_trusted_ingestion("tenant-a/topic/object")
                .is_err()
        );
    }

    #[test]
    fn trusted_ingestion_rejects_each_missing_or_forged_field() {
        let trusted = AuthzHints {
            tenant: Some("tenant-a".to_owned()),
            viewers: Vec::new(),
            owner: Some("user-a".to_owned()),
            source_principal: Some("service:gateway".to_owned()),
            permission: Some("ingest".to_owned()),
            resource: Some("raw:tenant-a/topic/object".to_owned()),
            authentication_provenance: Some(
                "https://issuer.example".to_owned(),
            ),
            delegation_id: Some("delegation-1".to_owned()),
            gol_admission: Some("admission-1".to_owned()),
        };
        let mut invalid = Vec::with_capacity(11);

        let mut case = trusted.clone();
        case.tenant = None;
        invalid.push(case);
        let mut case = trusted.clone();
        case.owner = None;
        invalid.push(case);
        let mut case = trusted.clone();
        case.source_principal = Some("service:attacker".to_owned());
        invalid.push(case);
        let mut case = trusted.clone();
        case.permission = Some("view".to_owned());
        invalid.push(case);
        let mut case = trusted.clone();
        case.resource = Some("raw:tenant-b/topic/object".to_owned());
        invalid.push(case);
        let mut case = trusted.clone();
        case.authentication_provenance = Some(String::new());
        invalid.push(case);
        let mut case = trusted.clone();
        case.delegation_id = Some(String::new());
        invalid.push(case);
        let mut case = trusted.clone();
        case.gol_admission = Some(String::new());
        invalid.push(case);
        let mut case = trusted.clone();
        case.gol_admission = Some("admission with spaces".to_owned());
        invalid.push(case);
        let mut case = trusted.clone();
        case.gol_admission = Some("a".repeat(4097));
        invalid.push(case);
        let mut case = trusted;
        case.tenant = Some("tenant-b".to_owned());
        invalid.push(case);

        for hints in invalid {
            assert!(
                hints
                    .require_trusted_ingestion("tenant-a/topic/object")
                    .is_err()
            );
        }
    }

    #[test]
    fn pipeline_identity_exposes_complete_immutable_kafka_headers()
    -> Result<()> {
        let identity =
            PipelineIdentity::new("tenant-a", "daily", "revision-1")?;

        assert_eq!(
            identity.header_entries(),
            [
                (HEADER_TENANT_ID, "tenant-a"),
                (HEADER_PIPELINE_ID, "daily"),
                (HEADER_PIPELINE_REVISION, "revision-1"),
            ]
        );
        assert_eq!(identity.execution_identity(), "tenant-a/daily/revision-1");
        Ok(())
    }
}
