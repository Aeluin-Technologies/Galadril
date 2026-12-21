//! Closed acquisition commands, generation fences and ingestion selection.

use std::collections::BTreeMap;

use anyhow::Context;
use serde_json::json;

use super::*;

fn spec() -> SourceSpec {
    SourceSpec {
        connector: "file".into(),
        catalog_version: "4.18.5".into(),
        connection: "reports".into(),
        selection: "weekly".into(),
        interval_seconds: 1,
        group: "team".into(),
        pipeline_id: "capture".into(),
        revision_id: "a".repeat(20),
        source_id: "reports".into(),
        ontology_id: "demo.upload".into(),
        symbol_key: "demo.upload::Report".into(),
        file_name: "report.csv".into(),
        media_type: "text/csv".into(),
        classification: "internal".into(),
        purpose: "analysis".into(),
        retention_days: 1,
    }
}

fn command(action: SourceAction) -> SourceChange {
    SourceChange {
        id: "sample".into(),
        action,
        spec: matches!(action, SourceAction::Create | SourceAction::Update)
            .then(spec),
    }
}

#[test]
fn all_commands_preserve_owner_and_generation_fences() -> Result<()> {
    use SourceAction::{
        Activate, Create, Delete, Revoke, Suspend, Update, Validate,
    };
    use SourceState::{Active, Deleted, Draft, Revoked, Suspended, Validated};
    let mut records = BTreeMap::new();
    let mut version = 0;
    for (action, state, author, owner) in [
        (Create, Draft, "alice", "alice"),
        (Validate, Validated, "bob", "alice"),
        (Activate, Active, "bob", "alice"),
        (Suspend, Suspended, "bob", "alice"),
        (Activate, Active, "bob", "alice"),
        (Suspend, Suspended, "bob", "alice"),
        (Update, Draft, "bob", "bob"),
        (Revoke, Revoked, "alice", "bob"),
        (Delete, Deleted, "alice", "bob"),
    ] {
        let next = command(action).apply(&records, author)?;
        version += 1;
        assert_eq!(next.state, state);
        assert_eq!(next.version, version);
        assert_eq!(next.owner, owner);
        records.insert(next.id.clone(), next);
        for candidate in [
            Create, Update, Validate, Activate, Suspend, Revoke, Delete,
        ] {
            let allowed = match candidate {
                Create => false,
                Update => matches!(state, Draft | Suspended | Validated),
                Validate => state == Draft,
                Activate => matches!(state, Validated | Suspended),
                Suspend => state == Active,
                Revoke => !matches!(state, Revoked | Deleted),
                Delete => state == Revoked,
            };
            assert_eq!(
                command(candidate).apply(&records, "bob").is_ok(),
                allowed
            );
        }
    }
    Ok(())
}

#[test]
fn source_identity_and_quotas_are_bounded() -> Result<()> {
    let mut records = BTreeMap::new();
    for index in 0..32 {
        let mut create = command(SourceAction::Create);
        create.id = format!("source_{index}");
        let draft = create.apply(&records, "alice")?;
        records.insert(draft.id.clone(), draft);
    }
    assert!(command(SourceAction::Create).apply(&records, "alice").is_err());
    let first = records.get_mut("source_0").context("source")?;
    first.version = u64::MAX;
    let mut revoke = command(SourceAction::Revoke);
    revoke.id = "source_0".into();
    assert!(revoke.apply(&records, "alice").is_err());
    for id in ["", "file:x", "../", "é", "a.b", "a b", &"a".repeat(64)] {
        assert!(!slug(id));
    }
    Ok(())
}

#[test]
fn source_profiles_are_inert_and_closed() -> Result<()> {
    for (field, value) in [
        ("connector", json!("http://example.test/")),
        ("connection", json!("file:/tmp")),
        ("selection", json!("${header.some}")),
        ("file_name", json!("../x.txt")),
        ("media_type", json!("text/plain;charset=utf-8")),
        ("symbol_key", json!("other::Report")),
        ("purpose", json!("a b")),
        ("classification", json!("unknown")),
        ("group", json!("a/b")),
        ("retention_days", json!(3651)),
        ("interval_seconds", json!(0)),
    ] {
        let mut input = serde_json::to_value(spec())?;
        *input.get_mut(field).context("field")? = value;
        assert!(serde_json::from_value::<SourceSpec>(input)?.validate().is_err());
    }
    let mut input = serde_json::to_value(command(SourceAction::Create))?;
    input.as_object_mut().context("command")?.insert("owner".into(), json!("other"));
    assert!(serde_json::from_value::<SourceChange>(input).is_err());
    Ok(())
}

#[test]
fn source_requires_exact_pipeline_symbol_group_filename_and_media() -> Result<()> {
    let spec = spec();
    let route = PublishedIngestion::from_pipeline(
        &spec.pipeline_id,
        &spec.revision_id,
        &json!({
            "sources":[{"id":"reports","parser":"csv","group_id":"team",
                "schema_path":"reports.avsc",
                "match_pattern":"^a/raw/team/","content_types":["text/csv"]}],
            "pipeline":[{"step":"decode","type":"algorithm","input_from":["reports"]}]
        }),
    )?.pop().context("missing route")?;
    let mut binding = GolBindingRecord {
        pipeline_id: spec.pipeline_id.clone(),
        block_id: route.block_id.clone(),
        ontology_id: spec.ontology_id.clone(),
        generation: "g".into(),
        source_revision: "b".repeat(20),
        symbols: vec![spec.symbol_key.clone()],
        updated_at_ms: 0,
    };
    spec.verify_route("a", route.clone(), &binding)?;
    assert!(spec.verify_route("b", route.clone(), &binding).is_err());
    for changed in [
        SourceSpec { file_name: "x.txt".into(), ..spec.clone() },
        SourceSpec { media_type: "text/plain".into(), ..spec.clone() },
        SourceSpec { revision_id: "c".repeat(20), ..spec.clone() },
        SourceSpec { group: "other".into(), ..spec.clone() },
    ] {
        assert!(changed.verify_route("a", route.clone(), &binding).is_err());
    }
    binding.symbols.push("demo.upload::Other".into());
    assert!(spec.verify_route("a", route, &binding).is_err());
    Ok(())
}

#[test]
fn projected_sources_require_unique_ids_and_valid_pins() -> Result<()> {
    let source = command(SourceAction::Create).apply(&BTreeMap::new(), "a")?;
    let mut snapshot = Sources {
        revision: "a".repeat(20),
        items: vec![source.clone()],
    };
    snapshot.verify()?;
    snapshot.items.push(source);
    assert!(snapshot.verify().is_err());
    let last = snapshot.items.last_mut().context("missing source")?;
    last.id = "second".into();
    last.version = 0;
    assert!(snapshot.verify().is_err());
    Ok(())
}
