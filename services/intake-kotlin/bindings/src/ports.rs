//! Rust adapters reached exclusively by the local Camel process.
//! The caller owns scheduling and settlement. Dropping a session abandons
//! transient buffers without any implicit acknowledgment.

mod attempt;
mod batch;
mod destinations;
mod notification;
#[cfg(test)]
mod tests;

use anyhow::{Context, Result};
use galadril_ingestion_bronze::adapters::spi::kafka::SchemaCodec;
use galadril_ingestion_bronze::adapters::spi::permits::GatewayPermits;
use galadril_ingestion_bronze::adapters::spi::pipelines::RegistryPipelineCatalog;
use galadril_ingestion_bronze::adapters::spi::storage::S3Adapter;
use galadril_ingestion_bronze::application::Evidence;
use galadril_ingestion_bronze::application::pipeline::discover_local_schemas;
use galadril_ingestion_bronze::application::router::{
    PipelineRouter, ResolvedRoute,
};
use galadril_ingestion_bronze::config::{AppConfig, KafkaConfig};
use galadril_ingestion_bronze::domain::models::FileEvent;
use galadril_ingestion_bronze::domain::permits::PermitPhase;
use galadril_ingestion_bronze::domain::ports::{
    BlobStorage, ObjectMetadata, RetiredObject,
};
use galadril_ingestion_delivery::DeliveryKey;

use self::attempt::Attempt;
use self::batch::Batch;
use self::notification::Notification;

#[derive(Clone)]
pub(crate) struct Coordinates {
    pub(crate) tenant: String,
    pub(crate) pipeline: String,
    pub(crate) revision: String,
    pub(crate) source: String,
}

impl From<&ResolvedRoute> for Coordinates {
    fn from(route: &ResolvedRoute) -> Self {
        Self {
            tenant: route.identity.tenant_id().to_owned(),
            pipeline: route.identity.pipeline_id().to_owned(),
            revision: route.identity.revision_id().to_owned(),
            source: route.source_id.clone(),
        }
    }
}

pub(crate) struct Signed {
    pub(crate) pin: Coordinates,
    pub(crate) topic: String,
    pub(crate) key: String,
    pub(crate) value: Vec<u8>,
    pub(crate) mac: [u8; 32],
}

/// One connection serves a single synchronous, exclusively borrowed lane.
pub(crate) struct Ports {
    kafka: KafkaConfig,
    notifications: String,
    storage: S3Adapter,
    permits: GatewayPermits,
    router: PipelineRouter,
    codec: SchemaCodec,
    signer: DeliveryKey,
    message: Notification,
    attempt: Option<Attempt>,
}

fn bootstrap() -> Result<AppConfig> {
    let config = AppConfig::load()?;
    destinations::validate(
        &config,
        &std::env::var("GALADRIL_INGESTION_GATEWAY_URL")?,
    )?;
    Ok(config)
}

fn workload() -> Result<(AppConfig, DeliveryKey, GatewayPermits)> {
    Ok((
        bootstrap()?,
        DeliveryKey::load()?,
        GatewayPermits::from_environment()?,
    ))
}

fn observed(
    event: FileEvent,
    metadata: Result<ObjectMetadata>,
) -> Result<Option<Evidence>> {
    match metadata {
        Ok(facts) => Evidence::bind(event, facts).map(Some),
        Err(error) if error.is::<RetiredObject>() => Ok(None),
        Err(error) => Err(error),
    }
}

impl Ports {
    /// Validate destinations before accessing either mounted identity.
    pub(crate) async fn connect() -> Result<Self> {
        let (config, signer, permits) =
            tokio::task::spawn_blocking(workload).await??;
        Self::open_connectors(config, signer, permits).await
    }

    async fn open_connectors(
        config: AppConfig,
        signer: DeliveryKey,
        permits: GatewayPermits,
    ) -> Result<Self> {
        let storage = S3Adapter::new(
            &config.s3.endpoint,
            &config.s3.bucket,
            &config.s3.region,
            config.s3.access_key,
            config.s3.secret_key,
        )
        .await?;
        let client = galadril_registry::grpc::registry_client(
            &config.registry.endpoint,
        )?;
        let router = PipelineRouter::new(
            Box::new(RegistryPipelineCatalog::new(client)),
            10_000,
        );
        let schemas = discover_local_schemas("/schemas").await?;
        let codec =
            SchemaCodec::new(&config.kafka.schema_registry, schemas).await?;
        Ok(Self {
            kafka: config.kafka,
            notifications: config.s3.bucket_notifications,
            storage,
            permits,
            router,
            codec,
            signer,
            message: Notification::default(),
            attempt: None,
        })
    }

    pub(crate) fn connection(&self) -> (&str, &str, &str) {
        (
            &self.kafka.brokers,
            &self.kafka.consumer_group,
            &self.notifications,
        )
    }

    /// Release every unconsumed slot, permit and buffer at settlement.
    pub(crate) fn clear(&mut self) {
        self.attempt = None;
        self.message = Notification::default();
    }

    pub(crate) fn open(&mut self, payload: &[u8]) -> Result<usize> {
        self.clear();
        self.message = Notification::decode(payload)?;
        Ok(self.message.len())
    }

    pub(crate) async fn inspect(
        &mut self,
        index: usize,
    ) -> Result<Option<String>> {
        self.attempt = None;
        let event = self.message.take(index)?;
        let metadata = self
            .storage
            .object_metadata(&event.bucket, &event.key)
            .await;
        let Some(evidence) = observed(event, metadata)? else {
            return Ok(None);
        };
        let tenant = evidence.request(PermitPhase::Read)?.tenant.to_owned();
        self.attempt = Some(Attempt::new(evidence));
        Ok(Some(tenant))
    }

    /// Authorization failures consume any reservation, including on timeout.
    pub(crate) async fn permit(
        &mut self,
        phase: PermitPhase,
    ) -> Result<Option<Coordinates>> {
        let mut attempt = self.attempt.take().context("Missing object")?;
        let result = attempt.permit(&self.permits, phase).await?;
        if result.is_some() &&
            matches!(phase, PermitPhase::Read | PermitPhase::Publish)
        {
            self.attempt = Some(attempt);
        }
        Ok(result)
    }

    pub(crate) async fn resolve(&mut self) -> Result<Coordinates> {
        let mut attempt = self.attempt.take().context("Missing object")?;
        let pin = attempt.resolve(&self.router, &self.notifications).await?;
        self.attempt = Some(attempt);
        Ok(pin)
    }

    pub(crate) async fn prepare(&mut self) -> Result<usize> {
        self.attempt
            .as_mut()
            .context("Missing object")?
            .prepare(&self.storage, &self.codec)
            .await
    }

    pub(crate) fn next(&mut self) -> Result<Signed> {
        self.attempt
            .as_mut()
            .context("Missing object")?
            .batch()?
            .sign(&self.signer)
    }
}
