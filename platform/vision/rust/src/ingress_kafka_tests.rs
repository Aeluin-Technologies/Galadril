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

fn with_schema_mount(
    check: impl FnOnce(&Path, &Path) -> Result<(), Box<dyn Error>>,
) -> Result<(), Box<dyn Error>> {
    let fixture =
        std::env::temp_dir().join(format!("vision-avro-{}", Uuid::new_v4()));
    std::fs::create_dir(&fixture)?;
    let result = (|| {
        let mount = fixture.join("avro");
        std::fs::create_dir(&mount)?;
        for name in PACKAGED_AVRO {
            std::fs::write(mount.join(name), TEXT)?;
        }
        check(&fixture, &mount)
    })();
    let cleanup = std::fs::remove_dir_all(fixture);
    result?;
    cleanup?;
    Ok(())
}

#[test]
fn operator_mounted_plugin_avro_is_available_to_its_published_source()
-> Result<(), Box<dyn Error>> {
    with_schema_mount(|_, mount| {
        std::fs::write(
            mount.join("finance.avsc"),
            br#"{"type":"record","name":"Entry","namespace":"plugin.finance","fields":[]}"#,
        )?;
        std::fs::write(mount.join("nullable.avsc"), br#"["null","long"]"#)?;
        let schemas = TrustedSchemas::packaged(mount)?;
        let artifact = json!({
            "sources":[{"id":"finance","topic":"raw.finance","schema_path":"schemas/avro/finance.avsc"}],
            "pipeline":[{"step":"store","type":"sink","input_from":["finance"]}]
        });
        let identity = PublicationId::new("tenant", "ledger", REVISION)?;
        let publication = Publication::from_runtime_definition(
            identity,
            artifact.to_string().as_bytes(),
        )?;
        assert_eq!(
            select_source(
                &publication,
                &schemas,
                "raw.finance",
                "plugin.finance.Entry",
                None
            ),
            Some("finance")
        );
        assert_eq!(
            select_source(
                &publication,
                &schemas,
                "raw",
                "plugin.finance.Entry",
                None
            ),
            None
        );
        assert_eq!(
            select_source(
                &publication,
                &schemas,
                "raw.finance",
                "other.finance.Entry",
                None
            ),
            None
        );
        assert_eq!(
            schemas.records.get("finance.avsc").map(String::as_str),
            Some("plugin.finance.Entry")
        );
        assert!(!schemas.records.contains_key("nullable.avsc"));
        Ok(())
    })
}

#[cfg(unix)]
#[test]
fn operator_mount_accepts_projected_files_only_inside_its_root()
-> Result<(), Box<dyn Error>> {
    use std::os::unix::fs::symlink;

    with_schema_mount(|fixture, mount| {
        let version = mount.join("..data");
        std::fs::create_dir(&version)?;
        std::fs::write(version.join("finance.avsc"), TEXT)?;
        symlink("..data/finance.avsc", mount.join("finance.avsc"))?;
        let schemas = TrustedSchemas::packaged(mount)?;
        assert!(schemas.records.contains_key("finance.avsc"));

        let outside = fixture.join("external.avsc");
        std::fs::write(&outside, TEXT)?;
        symlink(&outside, mount.join("external.avsc"))?;
        assert!(matches!(
            TrustedSchemas::packaged(mount),
            Err(IngressError::Configuration)
        ));
        Ok(())
    })
}
