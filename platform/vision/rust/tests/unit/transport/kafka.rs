//! Tests Kafka command envelopes and publication routing contracts.

use std::error::Error;

use rdkafka::message::{Headers as _, OwnedHeaders};
use uuid::Uuid;

use super::{BrokerTarget, ResourceClass, outgoing_headers};

#[test]
fn commands_follow_the_published_resource_lane() {
    assert_eq!(
        BrokerTarget::Command(ResourceClass::Gpu).topic(),
        "pipeline.commands.gpu.v1"
    );
    assert_eq!(
        BrokerTarget::Command(ResourceClass::Cpu).topic(),
        "pipeline.commands.cpu.v1"
    );
    assert_eq!(
        BrokerTarget::Command(ResourceClass::Causal).topic(),
        "pipeline.commands.causal.v1"
    );
}

#[test]
fn publishes_the_correlation_and_content_type_expected_by_faststream()
-> Result<(), Box<dyn Error>> {
    let correlation = Uuid::try_parse("e09c23bf-7ba1-4285-9d5a-e4ebf499498d")?;
    let headers: OwnedHeaders = outgoing_headers(correlation);
    let correlation_value = correlation.to_string();
    let expected = [
        ("content-type", Some(b"application/json".as_slice())),
        ("correlation_id", Some(correlation_value.as_bytes())),
    ];
    for field in expected {
        assert!(
            headers
                .iter()
                .any(|header| (header.key, header.value) == field)
        );
    }

    Ok(())
}
