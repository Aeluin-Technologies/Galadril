use serde_json::json;

use super::*;

const INVALID_MAP: &str = r#"{"type":"record","name":"Reading","namespace":"signalprobe","fields":[{"name":"count","type":"long"},{"name":"id","type":"string"},{"name":"source","type":"string"},{"name":"storage_path","type":"string"},{"name":"authz","type":{"type":"map","values":"string"}}]}"#;

const AUTHZ: &str = include_str!("../../../../schemas/avro/authz.avsc");
const OBSERVATION: &str =
    include_str!("../../../../schemas/avro/observation_context.avsc");

fn legacy() -> String {
    INVALID_MAP.replace(r#"{"type":"map","values":"string"}"#, AUTHZ)
}

fn specification() -> Value {
    json!({
        "artifact_sha256": "a".repeat(64),
        "schema_path":"signalprobe/events/v1.avsc",
        "parser":"json",
        "source_kind":"signalprobe",
        "avro_json": legacy()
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
    let legacy_schema = legacy();
    let mut compiled = source.clone();
    release.compile_source(&mut compiled)?;
    assert_eq!(
        compiled
            .get(SOURCE_SCHEMA_DOCUMENT_FIELD)
            .and_then(Value::as_str),
        Some(legacy_schema.as_str())
    );
    assert_eq!(
        compiled.get(SOURCE_SCHEMA_FIELD),
        Some(&serde_json::to_value(release.source_schema())?)
    );

    for (field, wrong_value) in [
        ("schema_path", "signalprobe/events/v2.avsc"),
        ("parser", "text"),
        ("source_kind", "unrelated"),
        (SOURCE_SCHEMA_DOCUMENT_FIELD, legacy_schema.as_str()),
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

fn release_with(parser: &str, schema: &str) -> Result<SourceRelease> {
    let mut candidate = specification();
    let fields = candidate.as_object_mut().context("Missing fixture")?;
    fields.insert("avro_json".into(), json!(schema));
    fields.insert("parser".into(), json!(parser));
    Ok(serde_json::from_value(candidate)?)
}

#[test]
fn source_writer_must_preserve_admission_and_tuple_identity() -> Result<()> {
    let schema = legacy();
    let mut legacy_authz: Value = serde_json::from_str(AUTHZ)?;
    legacy_authz
        .get_mut("fields")
        .and_then(Value::as_array_mut)
        .context("Missing shared authorization fields")?
        .retain(|field| {
            field.get("name").and_then(Value::as_str) !=
                Some("initiating_actor")
        });
    release_with("json", &schema.replace(AUTHZ, &legacy_authz.to_string()))?;
    assert!(release_with("json", INVALID_MAP).is_err());
    for name in [
        "tenant",
        "source_principal",
        "execution_identity",
        "authentication_provenance",
        "delegation_id",
        "requested_permission",
        "requested_resource",
        "gol_admission",
        "tuples",
        "resource",
        "relation",
        "subject",
        "storage_path",
    ] {
        let changed = schema.replace(&format!(r#""{name}""#), r#""other""#);
        assert!(release_with("json", &changed).is_err(), "{name}");
    }
    Ok(())
}

#[test]
fn source_writer_must_preserve_observation_and_binary_reference() -> Result<()>
{
    let authz: Value = serde_json::from_str(AUTHZ)?;
    let observation: Value = serde_json::from_str(OBSERVATION)?;
    let schema = json!({
        "name":"File", "type":"record", "fields":[
            {"name":"id","type":"string"},
            {"name":"source","type":"string"},
            {"name":"storage_path","type":"string"},
            {"name":"authz","type":["null",authz],"default":null},
            {"name":"observation","type":["null",observation],"default":null}
        ]
    })
    .to_string();
    let by_name = json!({
        "name":"File", "type":"record", "fields":[
            {"name":"template","type":["null",authz],"default":null},
            {"name":"authz","type":"com.galadril.auth.Authz"},
            {"name":"observation","type":observation}
        ]
    });
    release_with("binary", &by_name.to_string())?;
    for parser in [
        "image",
        "audio",
        "video",
        "document",
        "binary",
        "metadata",
        "passthrough",
    ] {
        release_with(parser, &schema)?;
        assert!(release_with(parser, &legacy()).is_err(), "{parser}");
    }
    for field in [
        "observation_id",
        "source_id",
        "object_key",
        "event_time",
        "ingestion_time",
        "input_type",
        "uri",
        "content_hash",
        "hash_algorithm",
        "media_type",
        "size_bytes",
        "idempotency_key",
    ] {
        let changed = schema.replace(&format!(r#""{field}""#), r#""other""#);
        assert!(release_with("json", &changed).is_err(), "{field}");
    }
    let wrong_size = schema.replace(
        r#""size_bytes","type":"long""#,
        r#""size_bytes","type":"string""#,
    );
    assert_ne!(wrong_size, schema);
    assert!(release_with("binary", &wrong_size).is_err());
    Ok(())
}
