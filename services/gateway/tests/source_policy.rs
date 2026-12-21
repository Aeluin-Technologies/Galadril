//! Operator grant tests with the embedded upstream catalogs.

#[path = "../src/domain/source_policy.rs"]
mod policy;

use anyhow::{Context, Result};
use galadril_registry::domain::acquisition::SourceSpec;
use policy::SourcePolicy;
use serde_json::{Value, json};

#[test]
fn acquisition_policy_requires_one_bounded_json_object() {
    let valid = br#"{"version":1,"connections":[],"plugins":[]}"#;
    let mut oversized = valid.to_vec();
    oversized.resize(2 * 1024 * 1024 + 1, b' ');
    for invalid in [
        oversized.as_slice(),
        b"[1,[],[]]",
        br#"{"version":1,"version":1,"connections":[],"plugins":[]}"#,
        br#"{"version":1,"connections":[],"plugins":[]} {}"#,
    ] {
        assert!(SourcePolicy::parse(invalid).is_err());
    }
}

fn grant() -> Value {
    json!({
        "worker": "north-a", "tenant": "north", "id": "public-feed",
        "connector": "http", "selections": ["roads", "air"],
        "classification": "public", "group": "transport", "max_bytes": 2048,
        "purpose": "routing", "retention_days": 3, "min_interval_seconds": 5
    })
}

fn load(connections: &[Value]) -> Result<SourcePolicy> {
    SourcePolicy::parse(&serde_json::to_vec(&json!({
        "version": 1, "connections": connections, "plugins": []
    }))?)
}

fn spec() -> SourceSpec {
    SourceSpec {
        connector: "http".into(),
        catalog_version: "camel-4.18.5-kamelets-4.18.3-v1".into(),
        connection: "public-feed".into(),
        selection: "roads".into(),
        interval_seconds: 10,
        group: "transport".into(),
        pipeline_id: "traffic".into(),
        revision_id: "a".repeat(32),
        source_id: "events".into(),
        ontology_id: "city".into(),
        symbol_key: "city::Observation".into(),
        file_name: "traffic.json".into(),
        media_type: "application/json".into(),
        classification: "public".into(),
        purpose: "routing".into(),
        retention_days: 1,
    }
}

#[test]
fn acquisition_policy_pins_tenant_release_and_budgets() -> Result<()> {
    let policy = load(&[grant()])?;
    assert_eq!(policy.approve("north", &spec())?.max_bytes, 2048);
    assert!(policy.approve("south", &spec()).is_err());
    assert!(policy.catalog.len() >= 487);
    for driver in ["http", "opcua", "camera", "geojson", "rte", "press"] {
        let reader = policy.reader(driver)?;
        assert!(reader.jvm && reader.native && reader.qualified);
    }
    assert!(!policy.reader("modbus")?.native);
    assert!(!policy.reader("modbus")?.qualified);
    assert!(policy.reader("file").is_err());
    for changed in [
        SourceSpec {
            purpose: "other".into(),
            ..spec()
        },
        SourceSpec {
            group: "other".into(),
            ..spec()
        },
        SourceSpec {
            selection: "other".into(),
            ..spec()
        },
        SourceSpec {
            retention_days: 4,
            ..spec()
        },
        SourceSpec {
            interval_seconds: 1,
            ..spec()
        },
        SourceSpec {
            catalog_version: "old".into(),
            ..spec()
        },
        SourceSpec {
            classification: "internal".into(),
            ..spec()
        },
        SourceSpec {
            connector: "file".into(),
            ..spec()
        },
    ] {
        assert!(policy.approve("north", &changed).is_err());
    }
    Ok(())
}

#[test]
fn acquisition_policy_forbids_shared_workers_and_execution() -> Result<()> {
    for (field, invalid) in [
        ("connector", json!("file")),
        ("worker", json!("../x")),
        ("tenant", json!("")),
        ("max_bytes", json!(8388609)),
        ("selections", json!(["x", "x"])),
        ("uri", json!("file:/x")),
    ] {
        let mut item = grant();
        item.as_object_mut()
            .context("fixture")?
            .insert(field.into(), invalid);
        assert!(load(&[item]).is_err());
    }
    let mut other = grant();
    other
        .as_object_mut()
        .context("fixture")?
        .insert("tenant".into(), json!("west"));
    assert!(load(&[grant(), other]).is_err());
    assert!(load(&[grant(), grant()]).is_err());
    Ok(())
}

#[test]
fn acquisition_plugin_needs_both_verified_references() -> Result<()> {
    use sha2::{Digest, Sha256};
    let route = json!({
        "id":"market", "title":"Market snapshots", "component":"kafka",
        "kamelet":"kafka-source", "adapter":"feed_v2", "digest":"b".repeat(64)
    });
    let manifest = json!({
        "schema_version":1,"id":"sample","version":"1.0.0",
        "capabilities":[],"bindings":{}, "acquisition_sources":[route]
    })
    .to_string();
    let approval = json!({
        "manifest_sha256":format!("{:x}", Sha256::digest(manifest.as_bytes())),
        "manifest":manifest, "source":"market", "adapter":"feed_v2", "digest":"b".repeat(64)
    });
    let mut profile = grant();
    profile
        .as_object_mut()
        .context("grant")?
        .insert("connector".into(), json!("market"));
    let parse = |entry: &Value| -> Result<SourcePolicy> {
        SourcePolicy::parse(&serde_json::to_vec(&json!({
            "version":1,"connections":[profile],"plugins":[entry]
        }))?)
    };
    let policy = parse(&approval)?;
    let installed = policy.reader("market")?;
    assert_eq!(installed.title, "Market snapshots");
    assert_eq!(installed.family, "plugin");
    assert!(installed.jvm && installed.native && !installed.qualified);
    assert!(installed.parameters.iter().any(
        |p| p.name == "bootstrapServers" && p.required && p.kind == "string"
    ));
    assert!(
        installed
            .parameters
            .iter()
            .all(|p| !p.name.to_ascii_lowercase().contains("password"))
    );
    let chosen = SourceSpec {
        connector: "market".into(),
        catalog_version: installed.version.clone(),
        ..spec()
    };
    assert!(policy.approve("north", &chosen).is_ok());
    assert!(policy.approve("south", &chosen).is_err());
    for property in ["manifest_sha256", "source", "adapter", "digest"] {
        let mut bad = approval.clone();
        bad.as_object_mut()
            .context("approval")?
            .insert(property.into(), json!("other"));
        assert!(parse(&bad).is_err());
    }
    Ok(())
}

#[test]
fn discovery_and_installation_never_imply_a_grant() -> Result<()> {
    let policy = load(&[])?;
    let matrix =
        include_str!("../../../platform/ingestion/catalog/readers.tsv");
    let mut remaining =
        policy.catalog.iter().filter(|item| item.installed).count();
    for row in matrix.lines().skip(1) {
        let fields = row.split('\t').collect::<Vec<_>>();
        let [id, family, _, jvm, native, simulator, real] = fields.as_slice()
        else {
            anyhow::bail!("Malformed reader matrix")
        };
        if *id == "plugin" {
            assert!(policy.reader(id).is_err());
            continue;
        }
        let item = policy.reader(id)?;
        assert_eq!(item.family, *family);
        assert_eq!(item.jvm, *jvm == "yes");
        assert_eq!(item.native, *native == "yes");
        assert_eq!(item.qualified, *simulator == "both");
        assert_eq!(*real, "none");
        remaining = remaining.checked_sub(1).context("Extra reader")?;
    }
    assert_eq!(remaining, 0);
    assert!(policy.connections.is_empty());
    assert!(policy.approve("north", &spec()).is_err());
    Ok(())
}
