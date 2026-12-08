//! Tests source release ordering and failure handling at ingress.

use std::error::Error;

use serde_json::json;

use super::*;

const SIGNALPROBE_SCHEMA: &str = r#"{"type":"record","name":"Reading","namespace":"signalprobe.events","fields":[{"name":"count","type":"long"}]}"#;

#[test]
fn published_plugin_source_schema_is_available_without_a_host_file()
-> Result<(), Box<dyn Error>> {
    let schemas = TrustedSchemas::default();
    let (schema, parsed) = SourceSchema::compile_avro(SIGNALPROBE_SCHEMA)?;
    let writer = SchemaIdentity::new(
        schema.fullname().to_owned(),
        SIGNALPROBE_SCHEMA.as_bytes(),
        Some(&parsed),
    );
    let identity = PublicationId::new(
        "tenant",
        "signalprobe",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let definition = json!({
        "sources":[{
            "id":"readings", "topic":"example.readings", "schema_path":"signalprobe/1.0/reading.avsc",
            "source_schema":schema, "source_schema_document":SIGNALPROBE_SCHEMA
        }],
        "pipeline":[{"step":"work","type":"forward","input_from":["readings"]}]
    });
    let publication = Publication::from_runtime_definition(
        identity.clone(),
        definition.to_string().as_bytes(),
    )?;
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "example.readings",
            &writer,
            Some("readings")
        ),
        Some("readings")
    );
    let replaced = SIGNALPROBE_SCHEMA.replace("long", "string");
    let (other, parsed) = SourceSchema::compile_avro(&replaced)?;
    let substituted = SchemaIdentity::new(
        other.fullname().to_owned(),
        replaced.as_bytes(),
        Some(&parsed),
    );
    assert_eq!(
        select_source(
            &publication,
            &schemas,
            "example.readings",
            &substituted,
            Some("readings")
        ),
        None
    );
    let mut invalid = definition;
    *invalid
        .pointer_mut("/sources/0/source_schema_document")
        .ok_or(IngressError::Configuration)? = json!(replaced);
    assert!(matches!(
        Publication::from_runtime_definition(
            identity,
            invalid.to_string().as_bytes()
        ),
        Err(crate::publication::PublicationError::InvalidDefinition)
    ));
    Ok(())
}
