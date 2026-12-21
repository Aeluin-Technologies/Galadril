//! Storage boundary for authenticated direct-upload promotion.

use std::collections::BTreeMap;
use std::time::Duration;

use anyhow::Result;

use crate::application::usecases::authorization::QueryContext;
use crate::domain::upload::{Declaration, Session};

/// Trusted metadata used to replace untrusted staging-object metadata.
pub struct UploadFinalization<'a> {
    pub digest_hex: &'a str,
    pub staging_key: &'a str,
    /// Binds the copy to the exact source bytes admitted by the host.
    pub staging_revision: &'a str,
    /// Trusted GOL admission replaces any receipt supplied in staging
    /// metadata.
    pub gol_admission: &'a str,
    pub destination_key: &'a str,
    pub tenant_id: &'a str,
    pub user_id: &'a str,
    pub authn_issuer: &'a str,
    pub delegation_id: &'a str,
    pub tagging_query: Option<&'a str>,
}

/// The server selects the storage network from the authenticated caller.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum UploadAudience {
    Interactive,
    Extension,
}

/// S3-compatible operations used by the upload application service.
#[async_trait::async_trait]
pub trait UploadStore: Send + Sync {
    /// Stage a server-side observation in quarantine, accepting an existing
    /// object only when its checksum and declared media type match.
    async fn stage_bytes(
        &self,
        _key: &str,
        _mime: &str,
        _bytes: Vec<u8>,
    ) -> Result<()> {
        anyhow::bail!("Source staging unavailable")
    }

    /// Writes a validated control at a fresh server-generated staging key.
    async fn stage_control(&self, key: &str, control: String) -> Result<()>;

    /// Returns the trusted ETag before requesting an ingress admission.
    async fn staging_revision(&self, staging_key: &str) -> Result<String>;
    /// Creates a short-lived direct PUT URL for one owner-scoped staging key.
    async fn presign_upload(
        &self,
        key: &str,
        expires_in: Duration,
        file: &Declaration,
        audience: UploadAudience,
    ) -> Result<(String, BTreeMap<String, String>)>;
    /// Inspect exactly the revision that the conditional copy will consume.
    async fn inspect(&self, session: &Session) -> Result<()>;
    /// Recover a prior successful copy by exact metadata and object revision.
    async fn promoted(&self, session: &Session) -> Result<Option<String>>;
    /// Delete only an exact, fenced copy after a lost promotion.
    async fn purge_unadmitted(&self, _session: &Session) -> Result<()> {
        anyhow::bail!("Upload reconciliation unavailable")
    }

    /// Delete only an abandoned quarantine object.
    async fn discard(&self, key: &str) -> Result<()>;

    /// Promotes one staged object under trusted tenant ownership metadata.
    async fn finalize_upload(
        &self,
        request: UploadFinalization<'_>,
    ) -> Result<String>;
}

/// Trusted GOL host boundary used before an immutable raw object is promoted.
#[async_trait::async_trait]
pub trait UploadAdmission: Send + Sync {
    /// Checks the bounded replay envelope before storage. Admission and
    /// evidence authorization still take place against the published graph.
    ///
    /// # Errors
    ///
    /// Rejects oversized controls, malformed coordinates, unpinned inputs
    /// and attempts to combine scenario changes with partition overrides.
    fn validate_scenario_replay(&self, control: &str) -> Result<()>;

    /// Checks the transfer against the admitted source without minting
    /// another worker capability for every outgoing broker batch.
    async fn authorize_dispatch(
        &self,
        session: &Session,
        context: &QueryContext,
    ) -> Result<bool>;

    /// Admits only an approved group, actor, input revision, and live context.
    async fn issue_ingress(
        &self,
        session: &crate::domain::upload::Session,
        context: &QueryContext,
    ) -> Result<String>;
}
