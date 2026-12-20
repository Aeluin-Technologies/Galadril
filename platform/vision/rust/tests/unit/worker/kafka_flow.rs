//! Opt-in vertical test against the isolated Redpanda service in the E2E
//! fixture.
//!
//! Start the pinned `redpanda` service from
//! `tests/e2e/environment/compose.yaml` with the existing E2E fixture
//! environment and without topic provisioning.
//! Set `VISION_TEST_KAFKA_BROKERS=127.0.0.1:19092` and pass one test name
//! with `--ignored` to the `galadril-vision` library test binary. Each test
//! provisions its own topics and requires fresh broker state. The inference
//! test uses in-process Gateway, ledger and read-only CPU inference fixtures.

use std::net::SocketAddr;

use rdkafka::admin::{AdminClient, AdminOptions, NewTopic, TopicReplication};
use rdkafka::client::DefaultClientContext;
use rdkafka::consumer::{BaseConsumer, Consumer as _, StreamConsumer};
use rdkafka::{ClientConfig, Message as _, Offset, TopicPartitionList};
use tokio::time::{sleep, timeout};
use vision_orchestration::model::Requirements;

use super::*;
use crate::admission::AdmissionError;
use crate::kafka::{
    BrokerError, BrokerTarget, CommandDelivery, KafkaPublisher, VisionKafka,
};

const INPUT: BrokerTarget = BrokerTarget::Command(ResourceClass::Gpu);
const SUCCESSOR: BrokerTarget = BrokerTarget::Command(ResourceClass::Cpu);
const BROKER_DEADLINE: Duration = Duration::from_secs(15);
const PARTITION: i32 = 0;

#[tokio::test]
#[ignore = "requires a fresh loopback Redpanda fixture configured by VISION_TEST_KAFKA_BROKERS"]
async fn kafka_releases_fresh_gol_outputs_before_acknowledging_inference()
-> Result<(), TestError> {
    let broker = IsolatedKafka::connect().await?;
    let fixture = Fixture::default();
    with_test_gateway(&fixture, |gate| async {
        let catalogue = published_catalogue()
            .map_err(|error| io::Error::other(error.to_string()))?;
        let template =
            command().map_err(|error| io::Error::other(error.to_string()))?;
        attest_fixture_input(&fixture, &template)?;
        let publisher = broker.publisher(&fixture)?;
        let delivery =
            broker.publish_and_receive(&publisher, &template).await?;
        let command = delivery.decode()?;
        assert_eq!(command.event_id(), template.event_id());
        assert_eq!(broker.committed_offset().await?, Offset::Invalid);

        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            publisher,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;

        let outcome = service
            .handle(&catalogue, ResourceClass::Gpu, command, &binding)
            .await?;
        assert_eq!(outcome, DeliveryOutcome::Completed);
        assert_eq!(broker.committed_offset().await?, Offset::Invalid);
        broker.assert_outputs(&template).await?;
        {
            let state = fixture.state()?;
            assert!(!state.permit);
            assert_eq!(
                state
                    .calls
                    .iter()
                    .copied()
                    .filter(|call| *call != "open")
                    .collect::<Vec<_>>(),
                [
                    "resume", "claim", "begin", "finish", "compute",
                    "complete", "begin", "finish", "begin", "finish", "begin",
                    "finish"
                ],
            );
        }

        broker.consumer.acknowledge(delivery)?;
        broker.wait_for_acknowledgement().await?;
        Ok(())
    })
    .await
}

#[tokio::test]
#[ignore = "requires a fresh loopback Redpanda fixture configured by VISION_TEST_KAFKA_BROKERS"]
async fn kafka_rejects_command_with_mismatched_tenant_scope()
-> Result<(), TestError> {
    let broker = IsolatedKafka::connect().await?;
    let template =
        command().map_err(|error| io::Error::other(error.to_string()))?;
    let scope = PublicationId::new(
        "other-tenant",
        template.identity().pipeline_id(),
        template.identity().revision_id(),
    )?;
    let producer = KafkaPublisher::connect(&broker.brokers)?;
    producer
        .publish_scoped(
            &scope,
            INPUT,
            template.event_id(),
            template.correlation_id(),
            &template,
        )
        .await?;
    let delivery =
        timeout(BROKER_DEADLINE, broker.consumer.receive()).await??;

    assert!(matches!(
        delivery.decode(),
        Err(BrokerError::Payload(AdmissionError::InvalidHeaders))
    ));
    assert_eq!(broker.committed_offset().await?, Offset::Invalid);
    broker.assert_no_outputs().await?;
    Ok(())
}

struct IsolatedKafka {
    brokers: String,
    group: String,
    consumer: VisionKafka,
}

impl IsolatedKafka {
    async fn connect() -> Result<Self, TestError> {
        let address: SocketAddr =
            std::env::var("VISION_TEST_KAFKA_BROKERS")?.parse()?;
        if !address.ip().is_loopback() {
            return Err(
                "The Vision smoke uses a dedicated loopback Redpanda fixture"
                    .into(),
            );
        }
        let brokers = address.to_string();
        let group = format!("vision-kafka-smoke-{}", Uuid::new_v4());
        let admin: AdminClient<DefaultClientContext> = ClientConfig::new()
            .set("bootstrap.servers", &brokers)
            .create()?;
        let topics = [
            INPUT,
            SUCCESSOR,
            BrokerTarget::Result,
            BrokerTarget::Lineage,
        ]
        .map(|target| {
            NewTopic::new(target.topic(), 1, TopicReplication::Fixed(1))
        });
        let options =
            AdminOptions::new().request_timeout(Some(BROKER_DEADLINE));
        for result in timeout(
            BROKER_DEADLINE,
            admin.create_topics(topics.iter(), &options),
        )
        .await??
        {
            result.map_err(|(topic, error)| {
                io::Error::other(format!(
                    "Expected a fresh Redpanda topic {topic}: {error}"
                ))
            })?;
        }
        let consumer =
            VisionKafka::connect(&brokers, &group, ResourceClass::Gpu)?;
        Ok(Self {
            brokers,
            group,
            consumer,
        })
    }

    fn publisher<'a>(
        &self,
        fixture: &'a Fixture,
    ) -> Result<BrokerPublisher<'a>, BrokerError> {
        Ok(BrokerPublisher {
            fixture,
            broker: KafkaPublisher::connect(&self.brokers)?,
        })
    }

    async fn publish_and_receive(
        &self,
        publisher: &BrokerPublisher<'_>,
        command: &PipelineCommand,
    ) -> Result<CommandDelivery<'_>, TestError> {
        publisher
            .broker
            .publish_scoped(
                command.identity(),
                INPUT,
                command.event_id(),
                command.correlation_id(),
                command,
            )
            .await?;
        Ok(timeout(BROKER_DEADLINE, self.consumer.receive()).await??)
    }

    async fn committed_offset(&self) -> Result<Offset, TestError> {
        let inspector: BaseConsumer =
            self.consumer_config(&self.group).create()?;
        tokio::task::spawn_blocking(move || {
            let mut query = TopicPartitionList::new();
            query.add_partition(INPUT.topic(), PARTITION);
            let committed = inspector.committed_offsets(query, Duration::from_secs(3))?;
            let partition = committed.find_partition(INPUT.topic(), PARTITION)
                .ok_or("The command partition is missing from the offset response")?;
            partition.error()?;
            Ok(partition.offset())
        }).await?
    }

    async fn wait_for_acknowledgement(&self) -> Result<(), TestError> {
        timeout(BROKER_DEADLINE, async {
            loop {
                match self.committed_offset().await? {
                    Offset::Offset(1) => return Ok::<(), TestError>(()),
                    Offset::Invalid => sleep(Duration::from_millis(100)).await,
                    actual => {
                        return Err(format!(
                            "Unexpected committed input offset {actual:?}"
                        )
                        .into());
                    },
                }
            }
        })
        .await??;
        Ok(())
    }

    fn consumer_config(&self, group: &str) -> ClientConfig {
        let mut config = ClientConfig::new();
        config
            .set("bootstrap.servers", &self.brokers)
            .set("group.id", group)
            .set("enable.auto.commit", "false")
            .set("enable.auto.offset.store", "false");
        config
    }

    async fn assert_no_outputs(&self) -> Result<(), TestError> {
        let observer: BaseConsumer = self
            .consumer_config(&format!("{}-outputs", self.group))
            .create()?;
        tokio::task::spawn_blocking(move || {
            for target in
                [BrokerTarget::Result, SUCCESSOR, BrokerTarget::Lineage]
            {
                let topic = target.topic();
                let offsets = observer.fetch_watermarks(
                    topic,
                    PARTITION,
                    BROKER_DEADLINE,
                )?;
                assert_eq!(offsets, (0, 0), "Unexpected output on {topic}");
            }
            Ok(())
        })
        .await?
    }

    async fn assert_outputs(
        &self,
        input: &PipelineCommand,
    ) -> Result<(), TestError> {
        let observer: StreamConsumer = self
            .consumer_config(&format!("{}-outputs", self.group))
            .create()?;
        let mut assignment = TopicPartitionList::new();
        assignment.add_partition_offset(
            BrokerTarget::Result.topic(),
            PARTITION,
            Offset::Beginning,
        )?;
        assignment.add_partition_offset(
            SUCCESSOR.topic(),
            PARTITION,
            Offset::Beginning,
        )?;
        observer.assign(&assignment)?;

        let (mut result, mut successor) = (None, None);
        for _ in 0..2 {
            let message = timeout(BROKER_DEADLINE, observer.recv()).await??;
            let body = message.payload().ok_or("Missing published body")?;
            if message.topic() == BrokerTarget::Result.topic() {
                assert!(
                    result
                        .replace(serde_json::from_slice::<Value>(body)?)
                        .is_none()
                );
            } else if message.topic() == SUCCESSOR.topic() {
                assert!(
                    successor
                        .replace(PipelineCommand::decode(body)?)
                        .is_none()
                );
            } else {
                return Err("Unexpected output topic".into());
            }
        }
        let result = result.ok_or("A protected result was not published")?;
        let successor =
            successor.ok_or("A signed successor was not published")?;
        assert_eq!(result.get("command_id"), Some(&json!(input.event_id())));
        assert_eq!(
            result.get("correlation_id"),
            Some(&json!(input.correlation_id()))
        );
        assert_eq!(result.get("status"), Some(&json!("completed")));
        assert_eq!(
            result.pointer("/output/data/embedding"),
            Some(&json!([0.0, 1.0]))
        );
        assert!(result.get("admission").is_none_or(Value::is_null));
        assert_eq!(successor.identity(), input.identity());
        assert_eq!(successor.correlation_id(), input.correlation_id());
        assert_eq!(successor.step_id(), "sink");
        assert_eq!(successor.lineage(), Some("signed-successor"));
        assert_eq!(successor.admission(), None);
        Ok(())
    }
}

struct BrokerPublisher<'a> {
    fixture: &'a Fixture,
    broker: KafkaPublisher,
}

impl CommandPublisher for BrokerPublisher<'_> {
    async fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> Result<(), BrokerFailure> {
        {
            let state =
                self.fixture.state().map_err(|_| BrokerFailure::Rejected)?;
            assert!(
                state.permit,
                "Broker send must start inside a current GOL permit"
            );
        }
        let target = match event.destination {
            WorkerDestination::Lineage => BrokerTarget::Lineage,
            WorkerDestination::Results => BrokerTarget::Result,
            WorkerDestination::Commands(ResourceClass::Cpu) => SUCCESSOR,
            _ => return Err(BrokerFailure::Rejected),
        };
        self.broker
            .publish_scoped(
                scope,
                target,
                event.key.as_uuid(),
                event.correlation_id.as_uuid(),
                &event.payload,
            )
            .await
            .map_err(|error| match error {
                BrokerError::DeliveryUnconfirmed => BrokerFailure::Unconfirmed,
                _ => BrokerFailure::Rejected,
            })
    }
}
