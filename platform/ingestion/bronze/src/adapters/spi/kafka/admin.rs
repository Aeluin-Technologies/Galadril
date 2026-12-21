//! Provision only the configured notification topic.

use std::time::Duration;

use anyhow::{Context, Result, anyhow};
use rdkafka::ClientConfig;
use rdkafka::admin::{AdminClient, AdminOptions, NewTopic};
use rdkafka::types::RDKafkaErrorCode;

/// Ensures that Intake's notification topic is available before subscribing.
///
/// # Errors
///
/// Returns broker failures other than an existing topic.
pub async fn ensure_topic(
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

/// Prepare the notification topic without creating a producer or consumer.
///
/// # Errors
///
/// Fails on broker or provisioning errors other than an existing topic.
pub async fn provision(brokers: &str, topic: &str) -> Result<()> {
    let mut config = ClientConfig::new();
    config.set("bootstrap.servers", brokers);
    ensure_topic(&config, topic).await
}
