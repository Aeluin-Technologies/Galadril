//! Parses and validates deployment configuration before starting Vision.

use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::num::{NonZeroU16, NonZeroU32, NonZeroU64, NonZeroUsize};
use std::path::{Path, PathBuf};
use std::time::Duration;

use chrono::{DateTime, Utc};
use galadril_vision::publication::{
    PublicationError, PublicationId, ResourceClass, TenantId,
};
use serde::Deserialize;
use thiserror::Error;
use vision_orchestration::model::RayJournalScope;
use vision_orchestration::pool::{LocalPolicy, LocalProfile, ProfileError};
use vision_orchestration::ray::RayLimits;
use vision_orchestration::wire::{Requirements, ResourceVector, RuntimeName};

const CONFIGURATION_BYTES: u64 = 65_536;
pub(crate) const RAY_JOURNAL_DATABASE_ENV: &str =
    "VISION_RAY_JOURNAL_DATABASE_URL";
const EXECUTION_FRAME_BYTES: usize = 1_048_576;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct WorkerConfig {
    pub(crate) registry_endpoint: String,
    pub(crate) gateway_origin: String,
    pub(crate) gateway_key_file: PathBuf,
    pub(crate) brokers: String,
    pub(crate) consumer_group: String,
    pub(crate) lane: ResourceClass,
    pub(crate) publications: Vec<PublicationConfig>,
    pub(crate) runtime: Option<RuntimeConfig>,
    pub(crate) database_connections: NonZeroU32,
    pub(crate) command_concurrency: Option<CommandConcurrency>,
    pub(crate) lease_seconds: NonZeroU64,
    pub(crate) renew_seconds: NonZeroU64,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(try_from = "NonZeroUsize")]
pub(crate) struct CommandConcurrency(NonZeroUsize);

impl CommandConcurrency {
    pub(crate) const fn get(self) -> NonZeroUsize {
        self.0
    }
}

impl TryFrom<NonZeroUsize> for CommandConcurrency {
    type Error = ConfigurationError;

    fn try_from(value: NonZeroUsize) -> Result<Self, Self::Error> {
        if value.get() > 64 {
            return Err(ConfigurationError::CommandConcurrency);
        }
        Ok(Self(value))
    }
}

#[derive(Deserialize)]
#[serde(tag = "role", rename_all = "kebab-case")]
pub(crate) enum VisionConfig {
    Worker(Box<WorkerConfig>),
    Ingress(Box<IngressConfig>),
}

impl VisionConfig {
    pub(crate) fn load(path: &Path) -> Result<Self, ConfigurationError> {
        let file = File::open(path).map_err(|_| ConfigurationError::Read)?;
        let mut bytes = Vec::new();
        file.take(CONFIGURATION_BYTES + 1)
            .read_to_end(&mut bytes)
            .map_err(|_| ConfigurationError::Read)?;
        if u64::try_from(bytes.len()).unwrap_or(u64::MAX) > CONFIGURATION_BYTES
        {
            return Err(ConfigurationError::Document);
        }

        serde_json::from_slice(&bytes)
            .map_err(|_| ConfigurationError::Document)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct IngressConfig {
    pub(crate) registry_endpoint: String,
    pub(crate) gateway_origin: String,
    pub(crate) gateway_key_file: PathBuf,
    pub(crate) brokers: String,
    pub(crate) consumer_group: String,
    pub(crate) schema_registry: String,
    pub(crate) schema_directory: PathBuf,
    pub(crate) schema_capacity: NonZeroU64,
    pub(crate) tenants: Option<Vec<TenantId>>,
    pub(crate) causal_schedule: Option<CausalScheduleConfig>,
    #[serde(default)]
    pub(crate) attest_native_inputs: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CausalScheduleConfig {
    pub(crate) proofs_path: PathBuf,
    pub(crate) raw_bucket: String,
    pub(crate) after: DateTime<Utc>,
    pub(crate) replay_seconds: NonZeroU32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PublicationConfig {
    tenant: String,
    pipeline: String,
    revision: String,
    pub(crate) step: RuntimeName,
    pub(crate) profile: Option<RuntimeName>,
    pub(crate) resources: Option<Requirements>,
    pub(crate) resolution_mode: Option<ResolutionMode>,
    pub(crate) plugin_artifact: Option<PluginArtifactConfig>,
    pub(crate) gol_projection:
        Option<galadril_registry::gol::projection::ProjectionApproval>,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PluginArtifactConfig {
    pub(crate) artifact_sha256: galadril_vision::ArtifactDigest,
    pub(crate) permit: PathBuf,
}

#[derive(Clone, Copy, Default, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub(crate) enum ResolutionMode {
    #[default]
    Identity,
    ReadOnly,
}

impl PublicationConfig {
    pub(crate) fn identity(&self) -> Result<PublicationId, PublicationError> {
        PublicationId::new(&self.tenant, &self.pipeline, &self.revision)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RuntimeConfig {
    mode: RuntimeMode,
    journal_scope: Option<RayJournalScope>,
    #[serde(default)]
    program: PathBuf,
    args: Vec<String>,
    environment: BTreeMap<String, String>,
    capacity: ResourceVector,
    tenant_capacity: ResourceVector,
    worker_limit: NonZeroUsize,
    queue_capacity: NonZeroU16,
    idle_seconds: NonZeroU64,
    lifecycle_seconds: NonZeroU64,
    execution_seconds: NonZeroU64,
}

impl RuntimeConfig {
    /// Refuse host-selected executables and environments on published
    /// algorithms.
    pub(crate) fn check_execution_service(
        &self,
    ) -> Result<(), ConfigurationError> {
        if !matches!(self.mode, RuntimeMode::Execution) ||
            self.journal_scope.is_some() ||
            !self.program.as_os_str().is_empty() ||
            !self.args.is_empty() ||
            !self.environment.is_empty()
        {
            return Err(ConfigurationError::PluginIsolation);
        }
        Ok(())
    }

    /// Keep Vision's admission ceilings in addition to the remote pool quotas.
    pub(crate) fn execution_limits(
        &self,
    ) -> (vision_orchestration::supervisor::Supervisor, Duration) {
        (
            vision_orchestration::supervisor::Supervisor::new(
                self.capacity,
                self.tenant_capacity,
                self.worker_limit,
            ),
            Duration::from_secs(self.execution_seconds.get()),
        )
    }

    pub(crate) fn profile(
        self,
    ) -> Result<
        (RuntimeBackend, LocalProfile, LocalPolicy, RayLimits),
        ConfigurationError,
    > {
        if self.environment.contains_key(RAY_JOURNAL_DATABASE_ENV) {
            return Err(ConfigurationError::JournalCredentialInChild);
        }
        let backend = match (self.mode, self.journal_scope) {
            (RuntimeMode::Local, None) => RuntimeBackend::Local,
            (RuntimeMode::RayManaged, Some(scope)) => RuntimeBackend::Ray {
                mode: "managed",
                scope,
            },
            (RuntimeMode::Distributed, Some(scope)) => RuntimeBackend::Ray {
                mode: "distributed",
                scope,
            },
            _ => return Err(ConfigurationError::JournalScope),
        };

        let policy = LocalPolicy {
            queue_capacity: self.queue_capacity,
            max_frame_bytes: NonZeroUsize::new(EXECUTION_FRAME_BYTES)
                .ok_or(ConfigurationError::Document)?,
            idle_timeout: Duration::from_secs(self.idle_seconds.get()),
            lifecycle_timeout: Duration::from_secs(
                self.lifecycle_seconds.get(),
            ),
            execution_timeout: Duration::from_secs(
                self.execution_seconds.get(),
            ),
        };
        let limits = RayLimits {
            capacity: self.capacity,
            tenant_capacity: self.tenant_capacity,
            worker_limit: self.worker_limit,
            queue_capacity: policy.queue_capacity,
            idle_timeout: policy.idle_timeout,
            max_frame_bytes: policy.max_frame_bytes,
            operation_timeout: policy.lifecycle_timeout,
            execution_timeout: policy.execution_timeout,
        };
        let args = self.args.into_iter().map(Into::into).collect();
        let environment = self
            .environment
            .into_iter()
            .map(|(key, value)| (key.into(), value.into()))
            .collect();
        let profile = LocalProfile::new(self.program, args, environment)?;
        Ok((backend, profile, policy, limits))
    }
}

pub(crate) enum RuntimeBackend {
    Local,
    Ray {
        mode: &'static str,
        scope: RayJournalScope,
    },
}

#[derive(Deserialize)]
#[serde(rename_all = "kebab-case")]
enum RuntimeMode {
    Execution,
    Local,
    RayManaged,
    Distributed,
}

#[derive(Debug, Error)]
pub(crate) enum ConfigurationError {
    #[error("supply exactly one Vision worker configuration path")]
    Arguments,
    #[error("cannot read Vision worker configuration")]
    Read,
    #[error("invalid Vision worker configuration document")]
    Document,
    #[error("VISION_DATABASE_URL is missing or not UTF-8")]
    DatabaseCredential,
    #[error("Ray requires a journal scope and Local must omit it")]
    JournalScope,
    #[error("the Ray journal database credential is missing or not UTF-8")]
    JournalCredential,
    #[error(
        "the Ray journal database credential cannot be configured in a child"
    )]
    JournalCredentialInChild,
    #[error(
        "the configured Registry revision or supported step is not published"
    )]
    Publication,
    #[error("the worker lane needs at least one unique matching step binding")]
    Binding,
    #[error(
        "a scientific profile must belong to exactly one configured route"
    )]
    DuplicateProfile,
    #[error("command concurrency must be between 1 and 64")]
    CommandConcurrency,
    #[error(
        "the scientific route requires a runtime, profile and resource reservation"
    )]
    Runtime,
    #[error(
        "the algorithm requires a deployment-verified isolated plugin runtime"
    )]
    PluginIsolation,
    #[error("Ray driver or actor cessation is unconfirmed")]
    UnconfirmedShutdown,
    #[error(transparent)]
    Profile(#[from] ProfileError),
}

#[cfg(test)]
#[path = "../tests/unit/worker/config.rs"]
mod tests;
