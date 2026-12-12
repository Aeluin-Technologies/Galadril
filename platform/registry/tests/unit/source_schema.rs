use super::*;

#[test]
fn digest_preserves_the_avro_semantics_across_json_formatting() -> Result<()> {
    let first = SourceSchema::from_avro_json(br#"{
        "namespace":"example", "type":"record", "name":"Reading",
        "fields":[{"name":"observed","type":{"type":"long","logicalType":"timestamp-millis"},"default":0}]
    }"#)?;
    let reordered = SourceSchema::from_avro_json(br#"{"name":"Reading","namespace":"example","fields":[{"default":0,"name":"observed","type":{"logicalType":"timestamp-millis","type":"long"}}],"type":"record"}"#)?;
    let changed = SourceSchema::from_avro_json(br#"{"name":"Reading","namespace":"example","fields":[{"default":0,"name":"observed","type":"long"}],"type":"record"}"#)?;
    assert_eq!(first, reordered);
    assert_eq!(first.fullname(), "example.Reading");
    assert_eq!(first.fullname(), changed.fullname());
    assert_ne!(first.sha256(), changed.sha256());
    assert_eq!(
        serde_json::from_value::<SourceSchema>(serde_json::to_value(&first)?)?,
        first
    );
    Ok(())
}

#[test]
fn authoring_cannot_supply_a_compiled_schema_pin() -> Result<()> {
    let schema = SourceSchema::from_avro_json(
        br#"{"type":"record","name":"Reading","fields":[]}"#,
    )?;
    let mut draft = serde_json::json!({
        "name":"measurement",
        "sources":[{"id":"meter", "topic":"raw", "schema_path":"reading.avsc"}],
        "pipeline":[]
    });
    crate::domain::authoring::validate_draft(&draft)?;
    crate::domain::composition::references(&draft)?;
    let source = draft
        .pointer_mut("/sources/0")
        .and_then(Value::as_object_mut)
        .context("fixture source is missing")?;
    source.insert(
        SOURCE_SCHEMA_FIELD.to_owned(),
        serde_json::to_value(schema)?,
    );
    assert!(crate::domain::authoring::validate_draft(&draft).is_err());
    assert!(crate::domain::composition::references(&draft).is_err());
    Ok(())
}
