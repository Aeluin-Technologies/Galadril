//! Base primitives for local/remote Kafka actions.

mod consumer;
mod producer;

use std::time::Duration;

use anyhow::{Context, Result, anyhow};
pub use consumer::KafkaConsumerAdapter;
pub use producer::KafkaProducerAdapter;
use rdkafka::ClientConfig;
use rdkafka::admin::{AdminClient, AdminOptions, NewTopic};
use rdkafka::types::RDKafkaErrorCode;

/// Ensures that Intake's notification topic is available before subscribing.
pub(super) async fn ensure_topic(
    config: &ClientConfig,
    topic_name: &str,
) -> Result<()> {
    let admin_client: AdminClient<_> =
        config.create().context("Failed to create AdminClient")?;
    let new_topic = NewTopic::new(
        topic_name,
        1,
        rdkafka::admin::TopicReplication::Fixed(1),
    );
    let options =
        AdminOptions::new().operation_timeout(Some(Duration::from_secs(5)));

    let results = admin_client
        .create_topics(&[new_topic], &options)
        .await
        .context("Kafka topic creation request failed")?;
    let failure = results
        .into_iter()
        .filter_map(Result::err)
        .find(|(_, error)| *error != RDKafkaErrorCode::TopicAlreadyExists);
    if let Some((topic, error)) = failure {
        return Err(anyhow!("Failed to create topic {topic}: {error:?}"));
    }

    tracing::info!(
        event.name = "kafka.topic.available",
        topic = topic_name,
        "notification topic is available"
    );
    Ok(())
}
