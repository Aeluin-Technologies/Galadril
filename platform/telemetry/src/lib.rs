//! Role-aware OTLP/gRPC telemetry shared by Galadril binaries and libraries.
#![deny(unsafe_code, missing_docs)]

/// Generated schema types and structured instrumentation.
#[rustfmt::skip]
#[path = "generated/contract.rs"]
pub mod contract;

use std::env;
use std::time::Duration;

use anyhow::{Context as _, Result};
use opentelemetry::metrics::Meter;
use opentelemetry::trace::TracerProvider as _;
use opentelemetry::{InstrumentationScope, KeyValue, Value, global};
use opentelemetry_appender_tracing::layer::OpenTelemetryTracingBridge;
use opentelemetry_otlp::{LogExporter, MetricExporter, SpanExporter};
use opentelemetry_sdk::Resource;
use opentelemetry_sdk::logs::{BatchLogProcessor, SdkLoggerProvider};
use opentelemetry_sdk::metrics::{PeriodicReader, SdkMeterProvider};
use opentelemetry_sdk::propagation::TraceContextPropagator;
use opentelemetry_sdk::trace::{BatchSpanProcessor, SdkTracerProvider};
use tracing::level_filters::LevelFilter;
use tracing_log::{AsLog as _, LogTracer};
use tracing_subscriber::EnvFilter;
use tracing_subscriber::layer::SubscriberExt as _;

const DEFAULT_ENVIRONMENT: &str = "development";
const EXPORT_INTERVAL: Duration = Duration::from_secs(15);
const QUEUE_CAPACITY: usize = 2_048;
const EXPORT_BATCH_SIZE: usize = 512;

/// Selects whether telemetry owns exporters or contributes library
/// instruments.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TelemetryRole {
    /// Installs the process-wide subscriber, providers, and OTLP exporters.
    Binary,
    /// Uses the process-wide providers installed by the hosting binary.
    Library,
}

/// Typed telemetry configuration for executable and library runtimes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TelemetryConfig {
    /// Configures process-wide telemetry for an executable.
    Binary {
        /// OpenTelemetry service name.
        name: &'static str,
        /// Build or package version of the executable.
        version: &'static str,
    },
    /// Configures an instrumentation scope for a library crate.
    Library {
        /// OpenTelemetry instrumentation scope name.
        name: &'static str,
        /// Build or package version of the library.
        version: &'static str,
    },
}

impl TelemetryConfig {
    /// Returns the runtime role without configuring global telemetry state.
    pub const fn role(&self) -> TelemetryRole {
        match self {
            Self::Binary { .. } => TelemetryRole::Binary,
            Self::Library { .. } => TelemetryRole::Library,
        }
    }
}

/// Configures telemetry through a single role-aware entry point.
pub trait ConfigureTelemetry {
    /// Creates a scoped handle or installs process-wide telemetry for a
    /// binary. Initialize binary telemetry before obtaining library
    /// meters.
    ///
    /// # Errors
    ///
    /// Binary configuration fails without an active Tokio runtime, if an
    /// exporter cannot be constructed, or if a tracing subscriber is
    /// installed.
    fn configure(self) -> Result<Telemetry>;
}

/// Scoped meter and optional process-owned OpenTelemetry providers.
pub struct Telemetry {
    scope: InstrumentationScope,
    meter: Meter,
    providers: Option<TelemetryProviders>,
}

impl Telemetry {
    /// Returns the configured runtime role.
    pub const fn role(&self) -> TelemetryRole {
        if self.providers.is_some() {
            TelemetryRole::Binary
        } else {
            TelemetryRole::Library
        }
    }

    /// Returns the OpenTelemetry identity attached to emitted instruments.
    pub const fn scope(&self) -> &InstrumentationScope {
        &self.scope
    }

    /// Returns a meter bound to this binary or library instrumentation scope.
    pub const fn meter(&self) -> &Meter {
        &self.meter
    }

    /// Drains the owned exporters before the binary leaves the Tokio runtime.
    /// Library handles own no exporters and complete immediately.
    /// Use [`Self::shutdown_async`] from a single-threaded Tokio runtime.
    ///
    /// # Errors
    ///
    /// Returns the first shutdown error after attempting all owned providers.
    pub fn shutdown(self) -> Result<()> {
        match self.providers {
            Some(providers) => providers.shutdown(),
            None => Ok(()),
        }
    }

    /// Drains the owned exporters on a blocking worker so the current Tokio
    /// runtime can continue driving OTLP/gRPC during shutdown.
    ///
    /// # Errors
    ///
    /// Returns an error if binary telemetry has no active runtime, its worker
    /// cannot complete, or a provider fails to shut down.
    pub async fn shutdown_async(self) -> Result<()> {
        let Some(providers) = self.providers else {
            return Ok(());
        };
        let runtime = tokio::runtime::Handle::try_current().context(
            "async telemetry shutdown requires an active Tokio runtime",
        )?;
        runtime
            .spawn_blocking(move || providers.shutdown())
            .await
            .context("telemetry shutdown worker failed")?
    }
}

struct TelemetryProviders {
    logger_provider: SdkLoggerProvider,
    meter_provider: SdkMeterProvider,
    tracer_provider: SdkTracerProvider,
}

impl TelemetryProviders {
    fn shutdown(self) -> Result<()> {
        // Evaluate every shutdown before returning an error so one failed
        // exporter cannot prevent the remaining queues from being drained.
        let trace_result = self
            .tracer_provider
            .shutdown()
            .context("failed to shut down trace exporter");
        let metric_result = self
            .meter_provider
            .shutdown()
            .context("failed to shut down metric exporter");
        let log_result = self
            .logger_provider
            .shutdown()
            .context("failed to shut down log exporter");

        trace_result.and(metric_result).and(log_result)
    }
}

impl ConfigureTelemetry for TelemetryConfig {
    fn configure(self) -> Result<Telemetry> {
        let (name, version) = match self {
            Self::Binary { name, version } |
            Self::Library { name, version } => (name, version),
        };
        let scope = instrumentation_scope(name, version);
        let providers = match self {
            Self::Binary { .. } => Some(initialize_binary(name, version)?),
            Self::Library { .. } => None,
        };

        let meter = global::meter_with_scope(scope.clone());
        Ok(Telemetry {
            scope,
            meter,
            providers,
        })
    }
}

/// Installs the common OTLP/gRPC log, metric, trace, and W3C propagation
/// stack.
fn initialize_binary(
    service_name: &'static str,
    service_version: &'static str,
) -> Result<TelemetryProviders> {
    tokio::runtime::Handle::try_current()
        .context("OTLP/gRPC telemetry requires an active Tokio runtime")?;

    let resource = resource(service_name, service_version);

    // Each SDK processor owns a bounded queue and dedicated exporter worker.
    let span_exporter = SpanExporter::builder()
        .with_tonic()
        .build()
        .context("failed to build OTLP/gRPC span exporter")?;
    let span_processor = BatchSpanProcessor::builder(span_exporter)
        .with_batch_config(
            opentelemetry_sdk::trace::BatchConfigBuilder::default()
                .with_max_queue_size(QUEUE_CAPACITY)
                .with_max_export_batch_size(EXPORT_BATCH_SIZE)
                .with_scheduled_delay(Duration::from_secs(5))
                .build(),
        )
        .build();
    let tracer_provider = SdkTracerProvider::builder()
        .with_resource(resource.clone())
        .with_span_processor(span_processor)
        .build();
    let tracer = tracer_provider.tracer(service_name);

    let metric_exporter = MetricExporter::builder()
        .with_tonic()
        .build()
        .context("failed to build OTLP/gRPC metric exporter")?;
    let metric_reader = PeriodicReader::builder(metric_exporter)
        .with_interval(EXPORT_INTERVAL)
        .build();
    let meter_provider = SdkMeterProvider::builder()
        .with_resource(resource.clone())
        .with_reader(metric_reader)
        .build();

    let log_exporter = LogExporter::builder()
        .with_tonic()
        .build()
        .context("failed to build OTLP/gRPC log exporter")?;
    let log_processor = BatchLogProcessor::builder(log_exporter)
        .with_batch_config(
            opentelemetry_sdk::logs::BatchConfigBuilder::default()
                .with_max_queue_size(QUEUE_CAPACITY)
                .with_max_export_batch_size(EXPORT_BATCH_SIZE)
                .with_scheduled_delay(Duration::from_secs(5))
                .build(),
        )
        .build();
    let logger_provider = SdkLoggerProvider::builder()
        .with_resource(resource)
        .with_log_processor(log_processor)
        .build();

    let level = if cfg!(debug_assertions) {
        "debug"
    } else {
        "info"
    };
    let subscriber = tracing_subscriber::registry()
        .with(
            EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| EnvFilter::new(level)),
        )
        .with(OpenTelemetryTracingBridge::new(&logger_provider))
        .with(tracing_opentelemetry::layer().with_tracer(tracer));

    // Subscriber registration selects the process owner before it publishes
    // the providers. A competing attempt only disposes of its local workers.
    tracing::subscriber::set_global_default(subscriber)
        .context("failed to install telemetry subscriber")?;
    global::set_text_map_propagator(TraceContextPropagator::new());
    global::set_tracer_provider(tracer_provider.clone());
    global::set_meter_provider(meter_provider.clone());

    // The legacy log bridge has a separate global owner. A pre-existing
    // logger can keep handling its records without preventing OTLP startup.
    if LogTracer::builder()
        .with_max_level(LevelFilter::current().as_log())
        .init()
        .is_err()
    {
        tracing::warn!(
            name: "telemetry.log_bridge.unavailable",
            "an existing logger owns the legacy log facade"
        );
    }

    Ok(TelemetryProviders {
        logger_provider,
        meter_provider,
        tracer_provider,
    })
}

fn instrumentation_scope(
    name: &'static str,
    version: &'static str,
) -> InstrumentationScope {
    InstrumentationScope::builder(name)
        .with_version(version)
        .build()
}

fn resource(
    service_name: &'static str,
    service_version: &'static str,
) -> Resource {
    let environment = env::var("DEPLOYMENT_ENVIRONMENT")
        .unwrap_or_else(|_| DEFAULT_ENVIRONMENT.to_owned())
        .to_lowercase();
    let instance_id = env::var("HOSTNAME")
        .unwrap_or_else(|_| "unknown-host".to_owned())
        .to_lowercase();
    Resource::builder()
        .with_service_name(service_name)
        .with_attributes([
            KeyValue::new("service.version", service_version),
            KeyValue::new("deployment.environment.name", environment),
            KeyValue::new("service.instance.id", instance_id),
            KeyValue::new("telemetry.sdk.language", Value::from("rust")),
        ])
        .build()
}

#[cfg(test)]
mod tests {
    use std::sync::{Mutex, mpsc};

    use opentelemetry::Key;
    use opentelemetry::trace::{Span as _, Tracer as _};
    use opentelemetry_sdk::error::{OTelSdkError, OTelSdkResult};
    use opentelemetry_sdk::trace::{SpanData, SpanProcessor};

    use super::*;

    #[derive(Debug)]
    struct RuntimeDependentShutdown(Mutex<mpsc::Receiver<()>>);

    impl SpanProcessor for RuntimeDependentShutdown {
        fn on_start(
            &self,
            _span: &mut opentelemetry_sdk::trace::Span,
            _context: &opentelemetry::Context,
        ) {
        }

        fn on_end(&self, _span: SpanData) {}

        fn force_flush(&self) -> OTelSdkResult {
            Ok(())
        }

        fn shutdown_with_timeout(&self, timeout: Duration) -> OTelSdkResult {
            let receiver = self.0.lock().map_err(|_| {
                OTelSdkError::InternalFailure(
                    "shutdown probe lock poisoned".into(),
                )
            })?;
            let deadline = timeout.min(Duration::from_secs(2));
            receiver
                .recv_timeout(deadline)
                .map_err(|_| OTelSdkError::Timeout(deadline))
        }
    }

    #[test]
    fn async_shutdown_keeps_the_current_thread_runtime_progressing()
    -> Result<()> {
        let runtime = tokio::runtime::Builder::new_current_thread().build()?;
        runtime.block_on(async {
            let (send, receive) = mpsc::sync_channel(1);
            let meter_provider = SdkMeterProvider::builder().build();
            let scope =
                instrumentation_scope("galadril.shutdown-test", "1.0.0");
            let telemetry = Telemetry {
                meter: global::meter_with_scope(scope.clone()),
                scope,
                providers: Some(TelemetryProviders {
                    logger_provider: SdkLoggerProvider::builder().build(),
                    meter_provider,
                    tracer_provider: SdkTracerProvider::builder()
                        .with_span_processor(RuntimeDependentShutdown(
                            Mutex::new(receive),
                        ))
                        .build(),
                }),
            };
            let runtime_work = tokio::spawn(async move { send.try_send(()) });

            telemetry.shutdown_async().await?;
            runtime_work.await??;
            Ok(())
        })
    }

    #[test]
    fn binary_configuration_reports_an_inactive_runtime() -> Result<()> {
        let result = TelemetryConfig::Binary {
            name: "galadril.no-runtime-test-binary",
            version: "1.0.0",
        }
        .configure();

        let Err(error) = result else {
            anyhow::bail!("configured OTLP exporters without a Tokio runtime");
        };
        assert_eq!(
            error.to_string(),
            "OTLP/gRPC telemetry requires an active Tokio runtime"
        );

        Ok(())
    }

    #[test]
    fn rejected_subscriber_preserves_global_providers() -> Result<()> {
        tracing::subscriber::set_global_default(
            tracing_subscriber::registry(),
        )?;
        let runtime = tokio::runtime::Builder::new_current_thread().build()?;
        let _runtime = runtime.enter();

        let result = TelemetryConfig::Binary {
            name: "galadril.rejected-test-binary",
            version: "1.0.0",
        }
        .configure();

        let Err(error) = result else {
            anyhow::bail!("accepted a second global tracing subscriber");
        };
        assert_eq!(
            error.to_string(),
            "failed to install telemetry subscriber"
        );
        assert!(
            !global::tracer("galadril.test-probe")
                .start("probe")
                .is_recording(),
            "a rejected initialization replaced the global trace provider"
        );

        Ok(())
    }

    #[test]
    fn resource_contains_harmonized_required_attributes() {
        let resource = resource("galadril-test", "1.2.3");

        assert_eq!(
            resource.get(&Key::new("service.name")),
            Some(Value::from("galadril-test"))
        );
        assert_eq!(
            resource.get(&Key::new("service.version")),
            Some(Value::from("1.2.3"))
        );
        assert!(
            resource
                .get(&Key::new("deployment.environment.name"))
                .is_some()
        );
    }

    #[test]
    fn library_scope_contains_crate_identity() {
        let scope = instrumentation_scope("galadril.test-library", "4.2.0");

        assert_eq!(scope.name(), "galadril.test-library");
        assert_eq!(scope.version(), Some("4.2.0"));
    }

    #[test]
    fn library_configuration_exposes_a_scoped_meter_without_exporters()
    -> Result<()> {
        let telemetry = TelemetryConfig::Library {
            name: "galadril.test-library",
            version: "4.2.0",
        }
        .configure()?;

        assert_eq!(telemetry.role(), TelemetryRole::Library);
        assert!(telemetry.providers.is_none());
        assert_eq!(telemetry.scope().name(), "galadril.test-library");
        assert_eq!(telemetry.scope().version(), Some("4.2.0"));

        telemetry.shutdown()
    }

    #[test]
    fn configuration_variants_report_their_runtime_role() {
        assert_eq!(
            TelemetryConfig::Binary {
                name: "galadril.test-binary",
                version: "1.0.0",
            }
            .role(),
            TelemetryRole::Binary
        );
        assert_eq!(
            TelemetryConfig::Library {
                name: "galadril.test-library",
                version: "1.0.0",
            }
            .role(),
            TelemetryRole::Library
        );
    }
}
