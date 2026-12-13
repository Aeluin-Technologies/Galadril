//! At-least-once delivery for Vision's versioned Kafka topics.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use opentelemetry::propagation::Extractor;
use opentelemetry::{Context, global};
use rdkafka::ClientConfig;
use rdkafka::client::ClientContext;
use rdkafka::consumer::{
    BaseConsumer, CommitMode, Consumer, ConsumerContext, Rebalance,
    StreamConsumer,
};
use rdkafka::message::{
    BorrowedMessage, Header, Headers, Message, OwnedHeaders,
};
use rdkafka::producer::{FutureProducer, FutureRecord};
use serde::Serialize;
use thiserror::Error;
use tracing_opentelemetry::OpenTelemetrySpanExt;
use uuid::Uuid;

use crate::admission::{
    AdmissionError, MAX_PIPELINE_MESSAGE_BYTES, PIPELINE_HEADER,
    PipelineCommand, REVISION_HEADER, TENANT_HEADER,
    parse_publication_headers,
};
use crate::command_dispatch::PartitionDelivery;
use crate::gol::BrokerDeliveryError;
use crate::publication::{PublicationId, ResourceClass};

const DELIVERY_TIMEOUT: Duration = Duration::from_secs(10);

/// Broker destinations owned by the pipeline contract.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum BrokerTarget {
    /// Command lane selected by the admitted step.
    Command(ResourceClass),
    /// Durable result projection.
    Result,
    /// Durable execution lineage projection.
    Lineage,
    /// Durable terminal failure projection.
    DeadLetter,
}

impl BrokerTarget {
    /// Returns the existing versioned topic name for this destination.
    #[must_use]
    pub const fn topic(self) -> &'static str {
        match self {
            Self::Command(ResourceClass::Cpu) => "pipeline.commands.cpu.v1",
            Self::Command(ResourceClass::Gpu) => "pipeline.commands.gpu.v1",
            Self::Command(ResourceClass::Causal) => {
                "pipeline.commands.causal.v1"
            },
            Self::Result => "pipeline.results.v1",
            Self::Lineage => "pipeline.lineage.v1",
            Self::DeadLetter => "pipeline.dead-letter.v1",
        }
    }
}

/// A bounded broker error that does not reproduce command data.
#[derive(Debug, Error)]
pub enum BrokerError {
    /// Trusted configuration does not identify a usable broker and group.
    #[error("invalid Kafka client configuration")]
    Configuration,
    /// Receiving the next command failed.
    #[error("Kafka command receive failed")]
    Receive,
    /// The command failed schema validation.
    #[error("invalid Kafka command payload")]
    Payload(#[from] AdmissionError),
    /// The Kafka event exceeded the supported encoded size.
    #[error("Kafka message exceeds the frame limit")]
    Oversize,
    /// Serialization failed before the event could be submitted.
    #[error("Kafka event encoding failed")]
    Encoding,
    /// Delivery could not be confirmed, including a lost or late
    /// acknowledgement.
    #[error("Kafka event delivery is unconfirmed")]
    DeliveryUnconfirmed,
    /// The consumer could not record an acknowledged command.
    #[error("Kafka command acknowledgement failed")]
    Commit,
}

impl BrokerDeliveryError for BrokerError {
    fn is_confirmed_rejection(&self) -> bool {
        matches!(self, Self::Encoding | Self::Payload(_) | Self::Oversize)
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/transport/kafka.rs"]
mod tests;

/// A command topic delivery whose offset still belongs to the broker.
pub struct CommandDelivery<'a> {
    message: BorrowedMessage<'a>,
    epoch: u64,
}

impl PartitionDelivery for CommandDelivery<'_> {
    fn partition(&self) -> i32 {
        self.message.partition()
    }

    fn assignment_epoch(&self) -> u64 {
        self.epoch
    }
}

impl CommandDelivery<'_> {
    /// Decodes a bounded pipeline command from the broker payload.
    ///
    /// # Errors
    ///
    /// Rejects missing, oversized or invalid pipeline commands.
    pub fn decode(&self) -> Result<PipelineCommand, BrokerError> {
        let payload = self
            .message
            .payload()
            .ok_or(AdmissionError::InvalidCommand)?;
        if payload.len() > MAX_PIPELINE_MESSAGE_BYTES {
            return Err(BrokerError::Oversize);
        }

        let command = PipelineCommand::decode(payload)?;
        if let Some(headers) = self.message.headers() &&
            headers
                .iter()
                .any(|header| is_publication_header(header.key))
        {
            let identity = parse_publication_headers(
                headers.iter().map(|header| (header.key, header.value)),
            )?;
            if &identity != command.identity() {
                return Err(AdmissionError::InvalidHeaders.into());
            }
        }

        Ok(command)
    }

    /// Returns the service transport's inbound W3C trace context.
    #[must_use]
    pub fn trace_context(&self) -> Context {
        trace_context(self.message.headers())
    }
}

#[derive(Default)]
struct AssignmentContext {
    epoch: AtomicU64,
}

impl ClientContext for AssignmentContext {}

impl ConsumerContext for AssignmentContext {
    fn pre_rebalance(
        &self,
        _consumer: &BaseConsumer<Self>,
        _rebalance: &Rebalance<'_>,
    ) {
        self.epoch.fetch_add(1, Ordering::Relaxed);
    }
}

/// Private Kafka clients for one resource lane.
///
/// The consumer owns no automatic offset commit. An application must
/// acknowledge each delivery only after its durable transition and all
/// required broker releases. A caller processing one partition concurrently
/// must preserve offset order or provide a contiguous completion watermark.
pub struct VisionKafka {
    consumer: StreamConsumer<AssignmentContext>,
}

impl VisionKafka {
    /// Subscribes one command group to its trusted lane.
    ///
    /// # Errors
    ///
    /// Fails if client configuration or topic subscription is invalid.
    pub fn connect(
        brokers: &str,
        group: &str,
        lane: ResourceClass,
    ) -> Result<Self, BrokerError> {
        let consumer: StreamConsumer<AssignmentContext> = ClientConfig::new()
            .set("bootstrap.servers", brokers)
            .set("group.id", group)
            // Dropping queued deliveries on revocation requires the consumer
            // to refetch the whole prior assignment from committed offsets.
            .set("group.protocol", "classic")
            .set("partition.assignment.strategy", "range,roundrobin")
            .set("enable.auto.commit", "false")
            .set("enable.auto.offset.store", "false")
            .set("auto.offset.reset", "earliest")
            .set("max.poll.interval.ms", "900000")
            .create_with_context(AssignmentContext::default())
            .map_err(|_| BrokerError::Configuration)?;
        consumer
            .subscribe(&[BrokerTarget::Command(lane).topic()])
            .map_err(|_| BrokerError::Configuration)?;

        Ok(Self { consumer })
    }

    /// Receives one pending command without advancing the consumer offset.
    ///
    /// # Errors
    ///
    /// Returns an error when the Kafka consumer reports a failure.
    pub async fn receive(&self) -> Result<CommandDelivery<'_>, BrokerError> {
        let message = self
            .consumer
            .recv()
            .await
            .map_err(|_| BrokerError::Receive)?;
        Ok(CommandDelivery {
            message,
            epoch: self.assignment_epoch(),
        })
    }

    /// Returns the epoch last observed by the consumer's rebalance callback.
    #[must_use]
    pub fn assignment_epoch(&self) -> u64 {
        self.consumer.context().epoch.load(Ordering::Relaxed)
    }

    /// Schedules an offset commit after the caller has settled the delivery.
    ///
    /// A process or broker failure may replay the command. Revoked
    /// deliveries remain uncommitted and will be fetched again.
    ///
    /// # Errors
    ///
    /// Fails if the consumer cannot accept the offset commit.
    pub fn acknowledge(
        &self,
        delivery: CommandDelivery<'_>,
    ) -> Result<(), BrokerError> {
        let CommandDelivery { message, epoch } = delivery;
        if epoch != self.assignment_epoch() {
            return Ok(());
        }
        self.consumer
            .commit_message(&message, CommitMode::Async)
            .map_err(|_| BrokerError::Commit)
    }
}

/// Kafka producer shared by the trusted command and ingress application
/// services.
pub struct KafkaPublisher {
    producer: FutureProducer,
}

impl KafkaPublisher {
    /// Connects the producer to the configured broker.
    ///
    /// # Errors
    ///
    /// Returns an error when the producer rejects the configuration.
    pub fn connect(brokers: &str) -> Result<Self, BrokerError> {
        let producer = ClientConfig::new()
            .set("bootstrap.servers", brokers)
            .set("enable.idempotence", "true")
            .set("acks", "all")
            .set("message.timeout.ms", "10000")
            .create()
            .map_err(|_| BrokerError::Configuration)?;

        Ok(Self { producer })
    }

    /// Publishes an event and waits for the broker acknowledgement.
    ///
    /// The application owns the live GOL scope around this future. Abandoning
    /// the future does not prove that the broker rejected the event.
    ///
    /// # Errors
    ///
    /// Reports an invalid payload or unconfirmed delivery.
    pub async fn publish_scoped(
        &self,
        scope: &PublicationId,
        target: BrokerTarget,
        key: Uuid,
        correlation: Uuid,
        payload: &(impl Serialize + Sync),
    ) -> Result<(), BrokerError> {
        let payload =
            serde_json::to_vec(payload).map_err(|_| BrokerError::Encoding)?;
        if payload.len() > MAX_PIPELINE_MESSAGE_BYTES {
            return Err(BrokerError::Oversize);
        }

        let key = key.to_string();
        let record = FutureRecord::to(target.topic())
            .payload(payload.as_slice())
            .key(key.as_bytes())
            .headers(
                outgoing_headers(correlation)
                    .insert(Header {
                        key: TENANT_HEADER,
                        value: Some(scope.tenant_id()),
                    })
                    .insert(Header {
                        key: PIPELINE_HEADER,
                        value: Some(scope.pipeline_id()),
                    })
                    .insert(Header {
                        key: REVISION_HEADER,
                        value: Some(scope.revision_id()),
                    }),
            );
        self.producer
            .send(record, DELIVERY_TIMEOUT)
            .await
            .map(|_| ())
            .map_err(|_| BrokerError::DeliveryUnconfirmed)
    }
}

/// Extracts a standard trace context from a Kafka service hop.
#[must_use]
pub fn trace_context(headers: Option<&impl Headers>) -> Context {
    let Some(headers) = headers else {
        return Context::new();
    };

    global::get_text_map_propagator(|propagator| {
        propagator.extract(&KafkaTrace(headers))
    })
}

fn outgoing_headers(correlation: Uuid) -> OwnedHeaders {
    let correlation = correlation.to_string();
    let mut trace_headers = HashMap::new();
    let context = tracing::Span::current().context();
    global::get_text_map_propagator(|propagator| {
        propagator.inject_context(&context, &mut trace_headers)
    });

    trace_headers.into_iter().fold(
        OwnedHeaders::new()
            .insert(Header {
                key: "content-type",
                value: Some("application/json"),
            })
            .insert(Header {
                key: "correlation_id",
                value: Some(correlation.as_str()),
            }),
        |headers, (name, value)| {
            headers.insert(Header {
                key: &name,
                value: Some(value.as_str()),
            })
        },
    )
}

fn is_publication_header(name: &str) -> bool {
    [TENANT_HEADER, PIPELINE_HEADER, REVISION_HEADER]
        .iter()
        .any(|header| name.eq_ignore_ascii_case(header))
}

struct KafkaTrace<'a, H>(&'a H);

impl<H: Headers> Extractor for KafkaTrace<'_, H> {
    fn get(&self, key: &str) -> Option<&str> {
        self.0.iter().find_map(|header| {
            if header.key.eq_ignore_ascii_case(key) {
                return header
                    .value
                    .and_then(|value| std::str::from_utf8(value).ok());
            }

            None
        })
    }

    fn keys(&self) -> Vec<&str> {
        self.0.iter().map(|header| header.key).collect()
    }
}
