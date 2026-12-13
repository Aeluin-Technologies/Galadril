use serde_json::json;

use super::*;

const AVRO: &str = r#"{"type":"record","name":"Reading","namespace":"signalprobe","fields":[{"name":"count","type":"long"},{"name":"id","type":"string"},{"name":"source","type":"string"},{"name":"storage_path","type":"string"},{"name":"authz","type":{"type":"map","values":"string"}}]}"#;

fn specification() -> Value {
    json!({
        "artifact_sha256": "a".repeat(64),
        "schema_path":"signalprobe/events/v1.avsc",
        "parser":"json",
        "source_kind":"signalprobe",
        "avro_json": AVRO
    })
}

#[test]
fn release_compiles_only_its_exact_source_descriptor() -> Result<()> {
    let release: SourceRelease = serde_json::from_value(specification())?;
    assert_eq!(release.artifact_sha256(), "a".repeat(64));
    assert_eq!(release.source_schema().fullname(), "signalprobe.Reading");
    assert_ne!(release.artifact_sha256(), release.source_schema().sha256());
    assert_eq!(
        serde_json::from_value::<SourceRelease>(serde_json::to_value(
            &release
        )?)?,
        release
    );
    let source = json!({
        "id":"events", "capability_id":"signalprobe.input.events",
        "capability_version":"1.0.0", "schema_path":release.schema_path(),
        "parser":release.parser(), "source_kind":release.source_kind()
    });
    let mut compiled = source.clone();
    release.compile_source(&mut compiled)?;
    assert_eq!(
        compiled
            .get(SOURCE_SCHEMA_DOCUMENT_FIELD)
            .and_then(Value::as_str),
        Some(AVRO)
    );
    assert_eq!(
        compiled.get(SOURCE_SCHEMA_FIELD),
        Some(&serde_json::to_value(release.source_schema())?)
    );

    for (field, wrong_value) in [
        ("schema_path", "signalprobe/events/v2.avsc"),
        ("parser", "text"),
        ("source_kind", "unrelated"),
        (SOURCE_SCHEMA_DOCUMENT_FIELD, AVRO),
    ] {
        let mut substituted = source.clone();
        substituted
            .as_object_mut()
            .context("Fixture source object missing")?
            .insert(field.into(), json!(wrong_value));
        assert!(release.compile_source(&mut substituted).is_err());
        assert!(substituted.get(SOURCE_SCHEMA_FIELD).is_none());
    }
    Ok(())
}

#[test]
fn release_rejects_an_invalid_avro_graph_and_nonlocal_locator() -> Result<()> {
    for (field, value) in [
        (
            "avro_json",
            r#"{"type":"record","name":"Reading","fields":[{"name":"failed","type":"unknown.Record"}]}"#,
        ),
        ("avro_json", r#"{"type":"int"}"#),
        (
            "avro_json",
            r#"{"type":"record","name":"Reading","fields":[]}"#,
        ),
        ("schema_path", "signalprobe/../other.avsc"),
        ("schema_path", "signalprobe/events/v1.AVSC"),
        ("schema_path", "https://example.invalid/schema.avsc"),
        ("parser", "unsupported"),
    ] {
        let mut candidate = specification();
        candidate
            .as_object_mut()
            .context("Fixture source release missing")?
            .insert(field.into(), json!(value));
        assert!(serde_json::from_value::<SourceRelease>(candidate).is_err());
    }
    Ok(())
}
