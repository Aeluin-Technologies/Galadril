//! Tests Kafka ingress admission, routing and acknowledgement behavior.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::ingress::entry_commands;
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
    let expected = known_schema(TEXT)?;
    let other = SchemaIdentity::new("other.Text".to_owned(), b"", None);
    let mut schemas = TrustedSchemas::default();
    schemas.register("text.avsc", TEXT)?;

    assert_eq!(
        select_source(&publication, &schemas, "raw", &expected, Some("mail")),
        Some("mail")
    );
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "raw.archive",
            &expected,
            Some("mail")
        ),
        Some("archive")
    );
    assert_eq!(
        select_source(&publication, &schemas, "raw", &expected, None),
        None
    );
    assert_eq!(
        select_source(&publication, &schemas, "raw", &other, Some("mail")),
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
        let schema = br#"{"type":"record","name":"Entry","namespace":"plugin.finance","fields":[]}"#;
        let expected = known_schema(schema)?;
        let other =
            SchemaIdentity::new("other.finance.Entry".to_owned(), b"", None);
        std::fs::write(mount.join("finance.avsc"), schema)?;
        std::fs::write(mount.join("nullable.avsc"), br#"["null","long"]"#)?;
        let schemas = TrustedSchemas::packaged(mount)?;
        assert_eq!(
            schemas
                .records
                .get("avro/finance.avsc")
                .map(|schema| schema.name.as_str()),
            Some("plugin.finance.Entry")
        );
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
                &expected,
                None
            ),
            Some("finance")
        );
        assert_eq!(
            select_source(&publication, &schemas, "raw", &expected, None),
            None
        );
        assert_eq!(
            select_source(&publication, &schemas, "raw.finance", &other, None),
            None
        );
        assert_eq!(
            schemas
                .records
                .get("finance.avsc")
                .map(|schema| schema.name.as_str()),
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

#[test]
fn published_schema_digest_never_falls_back_to_record_fullname()
-> Result<(), Box<dyn Error>> {
    let mut schemas = TrustedSchemas::default();
    schemas.register("meter.avsc", TEXT)?;
    let identity = PublicationId::new("tenant", "meter", REVISION)?;
    let definition = json!({
        "sources": [{
            "id": "meter", "topic": "example.meter", "schema_path": "meter.avsc",
            "source_schema": {
                "fullname": "com.galadril.raw.Text",
                "sha256": "a".repeat(64)
            }
        }],
        "pipeline": [{"step":"work","type":"forward","input_from":["meter"]}]
    });
    let publication = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;

    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "example.meter",
            &known_schema(TEXT)?,
            Some("meter")
        ),
        None
    );
    Ok(())
}

fn known_schema(document: &[u8]) -> Result<SchemaIdentity, IngressError> {
    SchemaIdentity::mounted(document)?.ok_or(IngressError::Configuration)
}

#[test]
fn exact_installed_schema_is_selected_only_for_its_published_source()
-> Result<(), Box<dyn Error>> {
    let mut schemas = TrustedSchemas::default();
    schemas.register("meter.avsc", TEXT)?;
    let identity = PublicationId::new("tenant", "meter", REVISION)?;
    let definition = json!({
        "sources": [{
            "id":"meter", "topic":"example.meter", "schema_path":"meter.avsc",
            "source_schema": SourceSchema::from_avro_json(TEXT)?
        }, {
            "id":"legacy", "topic":"example.meter", "schema_path":"meter.avsc"
        }],
        "pipeline":[{"step":"work","type":"forward","input_from":["meter"]}]
    });
    let publication = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;
    let exact = known_schema(TEXT)?;
    let different_layout = br#"{"type":"record","name":"Text","namespace":"com.galadril.raw","fields":[{"name":"count","type":"int"}]}"#;
    let other = known_schema(different_layout)?;
    let different_structure =
        Schema::parse_str(std::str::from_utf8(different_layout)?)?;
    let changed_after_resolution = SchemaIdentity::new(
        exact.name.clone(),
        TEXT,
        Some(&different_structure),
    );
    assert_eq!(other.name, exact.name);
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "example.meter",
            &exact,
            Some("meter")
        ),
        Some("meter")
    );
    for writer in [&other, &changed_after_resolution] {
        assert_eq!(
            select_source(
                &publication,
                &schemas,
                "example.meter",
                writer,
                Some("meter")
            ),
            None
        );
    }
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "example.meter",
            &exact,
            Some("legacy")
        ),
        Some("legacy")
    );
    Ok(())
}

#[test]
fn scientific_entry_attests_the_exact_kafka_envelope_with_or_without_resolver()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    for published_role in [false, true] {
        let mut step = json!({
            "step":"lookup", "type":"algorithm", "input_from":["mail"],
            "capability_id":"utils.algorithm.email", "capability_version":"1.0.0"
        });
        if published_role {
            step.as_object_mut().ok_or("Missing fixture step")?.insert(
                "resource_resolver".to_owned(),
                json!({"capability_id":"fixture.resource.search","capability_version":"1.0.0"}),
            );
        }
        let definition = json!({
            "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
            "pipeline": [step]
        });
        let publication = Publication::from_runtime_definition(
            identity.clone(),
            &serde_json::to_vec(&definition)?,
        )?;
        let catalogue = PublicationCatalog::new([publication])?;
        let source =
            admit_source(&catalogue, &identity, "tenant", "mail", "raw")?;
        let route = source
            .publication()
            .step("lookup")
            .ok_or("Missing fixture route")?;
        let record = json!({
            "tenant_id":"tenant", "record_id":"record", "query":"needle",
            "storage_path":"s3://lake/tenant/raw/file",
            "resource_resolver":{"capability_id":"untrusted.requested.role"}
        });
        let record = record
            .as_object()
            .cloned()
            .ok_or("Missing fixture record")?;
        let commands = entry_commands(
            &source,
            record,
            Some("live-token".into()),
            Utc::now(),
        )?;
        let [mut command] =
            commands.try_into().map_err(|_| "Expected a single entry")?;
        let digest = entry_input_digest(route, &command, true)?;
        let digest =
            digest.ok_or("A scientific entry needs an input digest")?;
        assert!(matches!(
            entry_input_digest(route, &command, false),
            Err(IngressError::Authorization(GolError::Denied))
        ));
        command.release("server-proof".to_owned())?;
        let kafka_wire = serde_json::to_vec(&command)?;
        let delivered = PipelineCommand::decode(&kafka_wire)?;
        assert!(CommandInputDigest::calculate(&delivered)? == digest);
    }
    Ok(())
}

#[tokio::test]
async fn entry_admission_retries_only_unavailable_gateway()
-> Result<(), Box<dyn Error>> {
    use std::cell::Cell;

    let attempts = Cell::new(0);
    retry_entry_admission([Duration::ZERO; 2], || {
        let attempt = attempts.get() + 1;
        attempts.set(attempt);

        async move {
            if attempt < 3 {
                Err(GolError::Unavailable)
            } else {
                Ok(())
            }
        }
    })
    .await?;
    assert_eq!(attempts.get(), 3);

    for expected in
        [GolError::Denied, GolError::Invalid, GolError::Unavailable]
    {
        attempts.set(0);
        let result = retry_entry_admission([Duration::ZERO; 2], || {
            attempts.set(attempts.get() + 1);
            async { Err::<(), _>(expected) }
        })
        .await;
        assert!(matches!(result, Err(error) if error == expected));
        assert_eq!(
            attempts.get(),
            if expected == GolError::Unavailable {
                3
            } else {
                1
            }
        );
    }

    Ok(())
}

#[test]
fn only_confirmed_retirement_is_terminal_for_entry_authorization() {
    assert!(
        IngressError::Authorization(GolError::DeliveryRetired)
            .is_rejected_record()
    );
    for error in [GolError::Denied, GolError::Unavailable] {
        assert!(!IngressError::Authorization(error).is_rejected_record());
    }
}

#[test]
fn only_the_model_route_requires_an_attested_input()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    for strategy in ["slm", "regex"] {
        let graph = json!({
            "sources":[{"id":"mail","topic":"raw","schema_path":"record.avsc"}],
            "pipeline":[
                {"step":"classify","type":"route","routing":strategy,"input_from":["mail"],
                 "branches":{"legal":["yes"],"archive":["no"]}},
                {"step":"yes","type":"sink","input_from":["classify"]},
                {"step":"no","type":"sink","input_from":["classify"]}
            ],
        });
        let publication = Publication::from_runtime_definition(
            identity.clone(),
            &serde_json::to_vec(&graph)?,
        )?;
        let catalogue = PublicationCatalog::new([publication])?;
        let source =
            admit_source(&catalogue, &identity, "tenant", "mail", "raw")?;
        let route = source
            .publication()
            .step("classify")
            .ok_or("missing route")?;
        let record = json!({
            "tenant_id":"tenant", "record_id":"record",
            "storage_path":"s3://lake/tenant/raw/file",
            "raw_payload":{"content":"approved"}
        });
        let commands = entry_commands(
            &source,
            record.as_object().cloned().ok_or("missing record")?,
            Some("live-token".into()),
            Utc::now(),
        )?;
        let [command] = commands.as_slice() else {
            return Err("unexpected fan-out".into());
        };
        let digest = entry_input_digest(route, command, true)?;
        if strategy == "regex" {
            assert!(digest.is_none());
            assert!(entry_input_digest(route, command, false)?.is_none());
        } else {
            assert!(digest == Some(CommandInputDigest::calculate(command)?));
            assert!(matches!(
                entry_input_digest(route, command, false),
                Err(IngressError::Authorization(GolError::Denied))
            ));
        }
    }
    Ok(())
}

type WireHeader<'a> = (&'a str, Option<&'a [u8]>);

const OBSERVATION: &[u8] = b"51bfe5cd-5d50-5490-bb92-4ecfe01d0d83";
const BINARY: [WireHeader<'static>; 5] = [
    ("ce_specversion", Some(b"1.0")),
    ("ce_id", Some(OBSERVATION)),
    ("ce_source", Some(b"urn:galadril:intake")),
    ("ce_type", Some(b"io.galadril.ingestion.observation.v1")),
    ("content-type", Some(b"application/avro")),
];

fn accepted(key: &[u8], fields: &[WireHeader<'_>], authentic: bool) -> bool {
    use galadril_ingestion_delivery::{DeliveryKey, Frame, HEADER};

    let signer = DeliveryKey::from_bytes(&[37; 32]);
    let frame = Frame {
        topic: "raw",
        key,
        tenant: "tenant",
        pipeline: "mail",
        revision: REVISION,
        payload: &[0, 0, 0, 0, 12, 14],
    };
    let tag = signer.sign(frame);
    let mac = (HEADER, authentic.then_some(tag.as_ref()));
    validate_delivery(&signer, frame, || fields.iter().copied().chain([mac]))
        .is_ok()
}

#[test]
fn binary_delivery_requires_the_profile_and_a_single_valid_mac() {
    assert!(!accepted(OBSERVATION, &[], true));
    assert!(!accepted(b"legacy", &[], true));
    assert!(!accepted(b"legacy", &[], false));
    let mut fields = BINARY.to_vec();
    fields.reverse();
    fields.push(("traceparent", Some(b"untrusted")));
    assert!(accepted(OBSERVATION, &fields, true));
    assert!(!accepted(OBSERVATION, &fields, false));
    fields.push(("Galadril-Ingestion-Mac", None));
    assert!(!accepted(OBSERVATION, &fields, true));
}

#[test]
fn every_binary_attribute_is_unique_required_and_canonical() {
    for (index, (name, value)) in BINARY.iter().copied().enumerate() {
        let mut fields = BINARY.to_vec();
        fields.remove(index);
        assert!(!accepted(OBSERVATION, &fields, true));
        let alias = name.to_ascii_uppercase();
        let bad: &[u8] = &[255];
        for changed in [(name, None), (name, Some(bad)), (&alias, value)] {
            let mut corrupted = fields.clone();
            corrupted.push(changed);
            assert!(!accepted(OBSERVATION, &corrupted, true));
        }
        for duplicate in [name, &alias] {
            let mut repeated = BINARY.to_vec();
            repeated.push((duplicate, value));
            assert!(!accepted(OBSERVATION, &repeated, true));
        }
    }
}

#[test]
fn binary_delivery_rejects_extensions_and_requires_a_signed_observation_key() {
    for extra in ["ce_tenant", "CE_AUTHZ", "ce_datacontenttype"] {
        let mut fields = BINARY.to_vec();
        fields.push((extra, Some(b"tenant")));
        assert!(!accepted(OBSERVATION, &fields, true));
    }
    for header in BINARY {
        assert!(!accepted(OBSERVATION, &[header], true));
    }
    let different = b"51bfe5cd-5d50-5490-bb92-4ecfe01d0d84";
    assert!(!accepted(different, &BINARY, true));
    for malformed in [
        b"not-a-uuid".as_slice(),
        b"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        b"51bfe5cd-5d50-5490-0b92-4ecfe01d0d83",
        b"51BFE5CD-5D50-5490-BB92-4ECFE01D0D83",
    ] {
        let mut fields = BINARY;
        for (_, value) in fields.iter_mut().filter(|(k, _)| *k == "ce_id") {
            *value = Some(malformed);
        }
        assert!(!accepted(malformed, &fields, true));
    }
}

const SNAPSHOT_TOPIC: &str = "lab.raw.samples";
const SNAPSHOT_ROWS: i64 = 82;
const SNAPSHOT_TIMEOUT: Duration = Duration::from_secs(10);

fn snapshot_catalogue() -> Result<PublicationCatalog, Box<dyn Error>> {
    let identity = PublicationId::new(
        "lab",
        "daily",
        "0123456789abcdef0123456789abcdef",
    )?;
    let definition = json!({
        "sources": [{
            "id": "samples",
            "topic": SNAPSHOT_TOPIC,
            "parser": "csv",
            "match_pattern": r"^lab/raw/default/item-[0-9]+\.csv$",
            "group_id": "default",
            "content_types": ["text/csv"],
            "schema_path": "text.avsc"
        }],
        "pipeline": [{"step":"work","type":"forward","input_from":["samples"]}]
    });
    let pipeline = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;
    Ok(PublicationCatalog::new([pipeline])?)
}

fn expected_rows() -> HashMap<String, (u32, &'static str)> {
    let mut rows = HashMap::new();
    for slot in (0..40).chain([44]) {
        rows.insert(format!("item-{slot}-a"), (slot, "alpha"));
        rows.insert(format!("item-{slot}-b"), (slot, "beta"));
    }
    rows
}

#[test]
fn snapshot_pins_only_successful_rows_and_the_recovered_attempt()
-> Result<(), Box<dyn Error>> {
    let catalogue = snapshot_catalogue()?;
    assert_eq!(catalogue.publications().count(), 1);
    let rows = expected_rows();
    assert_eq!(i64::try_from(rows.len())?, SNAPSHOT_ROWS);
    assert_eq!(rows.get("item-44-b"), Some(&(44, "beta")));
    for slot in [40, 41, 42, 43, 45] {
        assert!(!rows.contains_key(&format!("item-{slot}-a")));
    }
    Ok(())
}

fn inspect_row(
    command: &PipelineCommand,
    key: &[u8],
    remaining: &mut HashMap<String, (u32, &'static str)>,
) -> Result<(), Box<dyn Error>> {
    use sha2::{Digest, Sha256};

    let record = command.payload().get("record").ok_or("missing record")?;
    let raw = record.get("raw_payload").ok_or("missing raw payload")?;
    let id = raw.get("id").and_then(Value::as_str).ok_or("missing id")?;
    let (slot, content) = remaining.remove(id).ok_or("duplicate or denied")?;
    let uri = format!("s3://lake/lab/raw/default/item-{slot}.csv");
    let handle = format!("renewed-{slot}");
    let csv = format!("id,content\nitem-{slot}-a,alpha\nitem-{slot}-b,beta\n");
    let hash = hex::encode(Sha256::digest(csv.as_bytes()));
    let object = record
        .pointer("/lineage/correlation_id")
        .and_then(Value::as_str)
        .ok_or("missing source identity")?;
    let observation = Uuid::new_v5(
        &Uuid::NAMESPACE_URL,
        format!("observation:{object}:{id}").as_bytes(),
    )
    .to_string();
    let delegation = format!("delegation-{slot}");
    let expected = [
        ("/raw_payload/content", content),
        ("/raw_payload/authz/initiating_actor", "alex"),
        ("/raw_payload/authz/authentication_provenance", "issuer"),
        ("/raw_payload/authz/delegation_id", delegation.as_str()),
        ("/source", "samples"),
        ("/payload_ref/content_hash", hash.as_str()),
        ("/lineage/idempotency_key", observation.as_str()),
    ];
    for (path, value) in expected {
        if record.pointer(path).and_then(Value::as_str) != Some(value) {
            return Err("snapshot projection mismatch".into());
        }
    }
    if command.admission() != Some(handle.as_str()) ||
        command.storage_path() != Some(uri.as_str()) ||
        command.entity_id() != Some(observation.as_str()) ||
        key != observation.as_bytes() ||
        raw.pointer("/authz/gol_admission").is_some()
    {
        return Err("snapshot evidence mismatch".into());
    }
    Ok(())
}

fn verify_watermarks(consumer: &StreamConsumer) -> Result<(), Box<dyn Error>> {
    let offsets =
        consumer.fetch_watermarks(SNAPSHOT_TOPIC, 0, SNAPSHOT_TIMEOUT)?;
    if offsets != (0, SNAPSHOT_ROWS) {
        return Err("unexpected delivery count".into());
    }
    Ok(())
}

/// The isolated Intake OCI targets supply a dedicated broker and temporary
/// signing key. Run the real decoder without any release or offset commit.
#[tokio::test]
#[ignore = "requires the isolated Intake observability network"]
async fn signed_broker_snapshot() -> Result<(), Box<dyn Error>> {
    let consumer: StreamConsumer = ClientConfig::new()
        .set("bootstrap.servers", "redpanda:9092")
        .set("group.id", "vision-snapshot")
        .set("enable.auto.commit", "false")
        .set("enable.auto.offset.store", "false")
        .set("allow.auto.create.topics", "false")
        .create()?;
    let metadata =
        consumer.fetch_metadata(Some(SNAPSHOT_TOPIC), SNAPSHOT_TIMEOUT)?;
    let [topic] = metadata.topics() else {
        return Err("unexpected topic inventory".into());
    };
    if topic.name() != SNAPSHOT_TOPIC || topic.partitions().len() != 1 {
        return Err("unexpected topic topology".into());
    }
    verify_watermarks(&consumer)?;
    let mut assignment = TopicPartitionList::new();
    assignment.add_partition_offset(
        SNAPSHOT_TOPIC,
        0,
        rdkafka::Offset::Beginning,
    )?;
    consumer.assign(&assignment)?;

    let catalogue = snapshot_catalogue()?;
    let decoder = IngressDecoder {
        delivery: galadril_ingestion_delivery::DeliveryKey::load()?,
        schema_registry: SrSettings::new_builder(
            "http://redpanda:8081".to_owned(),
        )
        .set_timeout(SCHEMA_TIMEOUT)
        .build()?,
        schemas: TrustedSchemas::packaged(Path::new("/schemas"))?,
        cache: Cache::new(1),
    };
    let mut remaining = expected_rows();
    let mut keys = BTreeSet::new();
    for offset in 0..SNAPSHOT_ROWS {
        let message =
            tokio::time::timeout(SNAPSHOT_TIMEOUT, consumer.recv()).await??;
        if message.offset() != offset ||
            !wire_headers(&message).any(|(name, _)| name == "ce_id")
        {
            return Err("missing binary CloudEvent".into());
        }
        let key = message.key().ok_or("missing observation key")?;
        let commands =
            decoder.commands(&catalogue, &message, Utc::now()).await?;
        let [command] = commands.as_slice() else {
            return Err("unexpected entry command count".into());
        };
        inspect_row(command, key, &mut remaining)?;
        if !keys.insert(key.to_vec()) {
            return Err("duplicate observation".into());
        }
    }
    if !remaining.is_empty() {
        return Err("incomplete observations".into());
    }
    verify_watermarks(&consumer)?;
    println!("\nVerified {SNAPSHOT_ROWS} signed Vision observations");
    Ok(())
}
