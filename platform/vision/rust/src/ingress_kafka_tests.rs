use std::error::Error;

use serde_json::json;

use super::*;
use crate::publication::PublicationId;

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const TEXT: &[u8] = br#"{"type":"record","name":"Text","namespace":"com.galadril.raw","fields":[]}"#;

fn publication() -> Result<Publication, Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let value = json!({
        "sources": [
            {"id":"mail","topic":"raw","schema_path":"text.avsc"},
            {"id":"archive","topic":"raw.archive","schema_path":"text.avsc"},
            {"id":"alternate","topic":"raw","schema_path":"text.avsc"}
        ],
        "pipeline": [{"step":"work","type":"forward","input_from":["mail"]}]
    });
    Ok(Publication::from_runtime_definition(
        identity,
        value.to_string().as_bytes(),
    )?)
}

#[test]
fn frame_parsing_preserves_the_avro_datum_without_copying()
-> Result<(), IngressError> {
    let bytes = [0, 0, 0, 0, 12, 14];
    let (schema, datum) = confluent_frame(&bytes)?;
    assert_eq!(schema, 12);
    assert_eq!(datum, [14]);
    assert!(matches!(
        confluent_frame(&[1, 0, 0, 0, 12]),
        Err(IngressError::Frame)
    ));
    assert!(matches!(
        confluent_frame(&[0, 0, 0, 0]),
        Err(IngressError::Frame)
    ));
    Ok(())
}

#[test]
fn available_sources_are_bound_to_the_exact_topic_and_qualified_schema()
-> Result<(), Box<dyn Error>> {
    let publication = publication()?;
    let mut schemas = TrustedSchemas::default();
    schemas.register("text.avsc", TEXT)?;

    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "raw",
            "com.galadril.raw.Text",
            Some("mail")
        ),
        Some("mail")
    );
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "raw.archive",
            "com.galadril.raw.Text",
            Some("mail")
        ),
        Some("archive")
    );
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "raw",
            "com.galadril.raw.Text",
            None
        ),
        None
    );
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "raw",
            "other.Text",
            Some("mail")
        ),
        None
    );
    Ok(())
}

#[test]
fn accepted_lineage_matches_existing_durable_id_and_causing_command()
-> Result<(), Box<dyn Error>> {
    let command = PipelineCommand::decode(&serde_json::to_vec(&json!({
        "schema_version":1,
        "event_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "causation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "occurred_at":"2026-12-05T10:00:00Z",
        "tenant_id":"tenant",
        "pipeline":format!("tenant/mail/{REVISION}"),
        "step":"work",
        "step_type":"forward",
        "resource_class":"cpu",
        "admission":"live-handle",
        "attributes": {"trace_id":"abcdef0123456789abcdef0123456789"}
    }))?)?;
    let lineage = AcceptedLineage::new(&command, command.occurred_at());
    let json = serde_json::to_value(&lineage)?;

    assert_eq!(
        lineage.event_id,
        Uuid::new_v5(&command.event_id(), b"lineage:accepted:0")
    );
    assert_eq!(lineage.causation_id, command.event_id());
    assert_eq!(
        json.get("trace_id").and_then(Value::as_str),
        Some("abcdef0123456789abcdef0123456789")
    );
    assert!(json.get("admission").is_none());
    Ok(())
}

#[test]
fn unchanged_topics_do_not_require_a_new_subscription() {
    let desired = BTreeSet::from(["raw", "raw.archive"]);
    let mut subscribed = TopicPartitionList::new();

    assert!(!subscription_matches(&subscribed, &desired));
    subscribed.add_topic_unassigned("raw.archive");
    subscribed.add_topic_unassigned("raw");
    assert!(subscription_matches(&subscribed, &desired));
    assert!(!subscription_matches(&subscribed, &BTreeSet::from(["raw"])));
    assert!(!subscription_matches(
        &subscribed,
        &BTreeSet::from(["raw", "raw.new"])
    ));
    assert!(subscription_matches(
        &TopicPartitionList::new(),
        &BTreeSet::new()
    ));
}
