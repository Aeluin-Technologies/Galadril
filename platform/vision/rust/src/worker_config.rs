use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::num::{NonZeroU16, NonZeroU32, NonZeroU64, NonZeroUsize};
use std::path::{Path, PathBuf};
use std::time::Duration;

use galadril_vision::publication::{
    PublicationError, PublicationId, ResourceClass,
};
use serde::Deserialize;
use thiserror::Error;
use vision_orchestration::pool::{LocalPolicy, LocalProfile, ProfileError};
use vision_orchestration::ray::RayLimits;
use vision_orchestration::wire::{Requirements, ResourceVector, RuntimeName};

const CONFIGURATION_BYTES: u64 = 65_536;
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
    pub(crate) lease_seconds: NonZeroU64,
    pub(crate) renew_seconds: NonZeroU64,
}

#[derive(Deserialize)]
#[serde(tag = "role", rename_all = "kebab-case")]
pub(crate) enum VisionConfig {
    Worker(Box<WorkerConfig>),
    Ingress(IngressConfig),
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
    pub(crate) tenants: Option<Vec<String>>,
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
}

impl PublicationConfig {
    pub(crate) fn identity(&self) -> Result<PublicationId, PublicationError> {
        PublicationId::new(&self.tenant, &self.pipeline, &self.revision)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RuntimeConfig {
    pub(crate) mode: RuntimeMode,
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
    pub(crate) fn profile(
        self,
    ) -> Result<(LocalProfile, LocalPolicy, RayLimits), ConfigurationError>
    {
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
            operation_timeout: policy
                .execution_timeout
                .max(policy.lifecycle_timeout),
        };
        let args = self.args.into_iter().map(Into::into).collect();
        let environment = self
            .environment
            .into_iter()
            .map(|(key, value)| (key.into(), value.into()))
            .collect();
        let profile = LocalProfile::new(self.program, args, environment)?;
        Ok((profile, policy, limits))
    }
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub(crate) enum RuntimeMode {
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
    #[error(
        "the configured Registry revision or supported step is not published"
    )]
    Publication,
    #[error("the worker lane needs at least one unique matching step binding")]
    Binding,
    #[error(
        "the scientific route requires a runtime, profile and resource reservation"
    )]
    Runtime,
    #[error("Ray driver or actor cessation is unconfirmed")]
    UnconfirmedShutdown,
    #[error(transparent)]
    Profile(#[from] ProfileError),
}

#[cfg(test)]
#[path = "worker_config_tests.rs"]
mod tests;
