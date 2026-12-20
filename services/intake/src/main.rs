//! Galadril bronze layer for data ingestion.
#![deny(unsafe_code, missing_docs)]

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

use anyhow::Context;
use galadril_telemetry::{ConfigureTelemetry as _, TelemetryConfig};
use intake::adapters::spi::kafka::{
    KafkaConsumerAdapter, KafkaProducerAdapter,
};
use intake::adapters::spi::permits::GatewayPermits;
use intake::adapters::spi::pipelines::RegistryPipelineCatalog;
use intake::adapters::spi::storage::S3Adapter;
use intake::application::IngestionService;
use intake::application::router::PipelineRouter;
use intake::config::AppConfig;

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let telemetry = TelemetryConfig::Binary {
        name: "galadril-intake",
        version: env!("CARGO_PKG_VERSION"),
    }
    .configure()?;

    let result = async {
        let config = AppConfig::load()?;
        tracing::info!(
            event.name = "service.config.loaded",
            "bootstrap infrastructure configuration loaded"
        );

        let storage =
            S3Adapter::new(
                &config.s3.endpoint,
                &config.s3.bucket,
                &config.s3.region,
                config.s3.access_key,
                config.s3.secret_key,
            )
            .await?;

        let raw_schemas = intake::application::pipeline::discover_local_schemas(
        "/schemas",
    )
    .await
    .context(
        "failed to perform async scan over local /schemas target storage",
    )?;

        let kafka_producer = KafkaProducerAdapter::new(
            &config.kafka.brokers,
            &config.kafka.schema_registry,
            raw_schemas,
        )
        .await?;

        let registry_client = galadril_registry::grpc::registry_client(
            &config.registry.endpoint,
        )?;
        let router = PipelineRouter::new(
            Box::new(RegistryPipelineCatalog::new(registry_client)),
            10_000,
        );
        let ingestion = IngestionService::new(
            Box::new(storage),
            Box::new(kafka_producer),
            router,
            Box::new(GatewayPermits::from_environment()?),
        );

        let consumer = KafkaConsumerAdapter::new(
            &config.kafka.brokers,
            &config.kafka.consumer_group,
            &config.s3.bucket_notifications,
            &ingestion,
        )
        .await?;

        tracing::info!(
            event.name = "service.ready",
            "galadril intake service ready"
        );
        consumer.run().await
    }
    .await;
    let shutdown_result = telemetry.shutdown();
    if result.is_err() && shutdown_result.is_err() {
        tracing::warn!(
            event.name = "telemetry.shutdown.failed",
            "telemetry shutdown failed after an Intake error"
        );
    }
    result.and(shutdown_result)
}
