use std::io::{Cursor, Write};

use anyhow::{Context, Result};
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipWriter};

use super::{MAX_ENTRIES, PluginArchiveReceipt};

const MANIFEST: &str = r#"{"id":"archive_fixture","version":"1.0.0","capabilities":[],"bindings":{}}"#;

fn archive(entries: &[(&str, &str, u32)]) -> Result<Vec<u8>> {
    archive_with(CompressionMethod::Stored, entries)
}

fn archive_with(
    method: CompressionMethod,
    entries: &[(&str, &str, u32)],
) -> Result<Vec<u8>> {
    let mut writer = ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default().compression_method(method);
    for (name, body, mode) in entries {
        let entry_options = options.unix_permissions(*mode);
        if name.ends_with('/') {
            writer.add_directory(*name, entry_options)?;
        } else {
            writer.start_file(*name, entry_options)?;
            writer.write_all(body.as_bytes())?;
        }
    }
    Ok(writer.finish()?.into_inner())
}

#[test]
fn nested_paths_have_one_spelling_and_a_single_kind() -> Result<()> {
    let manifest = ("plugin.json", MANIFEST, 0o644);
    let directory = ("Docs/", "", 0o755);
    let document = ("Docs/Review.json", "{}", 0o644);
    let receipt = PluginArchiveReceipt::inspect(&archive(&[
        manifest, directory, document,
    ])?)?;
    assert_eq!(receipt.files, ["Docs/Review.json", "plugin.json"]);

    for (a, b) in [
        (("Docs/a.json", "{}", 0o644), ("docs/b.json", "{}", 0o644)),
        (directory, ("docs/a.json", "{}", 0o644)),
        (
            ("Data.json", "{}", 0o644),
            ("Data.json/a.json", "{}", 0o644),
        ),
    ] {
        for pair in [[a, b], [b, a]] {
            let [first, second] = pair;
            assert!(
                PluginArchiveReceipt::inspect(&archive(&[
                    manifest, first, second
                ])?)
                .is_err(),
                "{pair:?}"
            );
        }
    }
    Ok(())
}

#[test]
fn platform_aliases_and_executable_resources_are_rejected() -> Result<()> {
    let manifest = ("plugin.json", MANIFEST, 0o644);
    for name in [
        "Nul.json",
        "docs/PrN/example.json",
        "CoM1.md",
        "LPT9/data.json",
        "docs./data.json",
        "docs/./data.json",
        "docs//data.json",
        "active.py",
        "docs/review.MD",
        "ontology.GOL",
        "active.wasm",
    ] {
        assert!(
            PluginArchiveReceipt::inspect(&archive(&[
                manifest,
                (name, "{}", 0o644)
            ])?)
            .is_err(),
            "{name}"
        );
    }
    assert!(
        PluginArchiveReceipt::inspect(&archive(&[
            manifest,
            ("readme.md", "Ordinary text", 0o755),
        ])?)
        .is_err()
    );
    Ok(())
}

#[test]
fn declarations_require_one_value_for_each_json_key() -> Result<()> {
    let manifest = ("plugin.json", MANIFEST, 0o644);
    let valid = r#"{"matrix":[{"key":1},{"key":2}],"key":3}"#;
    PluginArchiveReceipt::inspect(&archive(&[
        manifest,
        ("data.json", valid, 0o644),
    ])?)?;
    for ambiguous in [
        r#"{"key":1,"key":2}"#,
        r#"{"rows":[{"key":1,"\u006bey":2}]}"#,
        r#"{"left":{"right":{"count":0,"count":1}}}"#,
    ] {
        assert!(
            PluginArchiveReceipt::inspect(&archive(&[
                manifest,
                ("data.json", ambiguous, 0o644),
            ])?)
            .is_err(),
            "{ambiguous}"
        );
    }
    let manifest = r#"{"id":"archive_fixture","version":"1.0.0","capabilities":[],"bindings":{},"requires":{"dependency":"1","dependency":"2"}}"#;
    assert!(
        PluginArchiveReceipt::inspect(&archive(&[(
            "plugin.json",
            manifest,
            0o644
        )])?)
        .is_err()
    );
    Ok(())
}

#[test]
fn zip_local_and_central_timestamps_agree() -> Result<()> {
    let mut bytes = archive(&[("plugin.json", MANIFEST, 0o644)])?;
    PluginArchiveReceipt::inspect(&bytes)?;
    let local_timestamp = bytes.get_mut(10).context("Fixture local header")?;
    *local_timestamp ^= 1;
    assert!(PluginArchiveReceipt::inspect(&bytes).is_err());
    Ok(())
}

#[test]
fn inventory_and_expansion_budgets_are_enforced() -> Result<()> {
    for count in [MAX_ENTRIES - 1, MAX_ENTRIES, MAX_ENTRIES + 1] {
        let names = (1..count)
            .map(|index| format!("records/item-{index}.json"))
            .collect::<Vec<_>>();
        let mut entries = vec![("plugin.json", MANIFEST, 0o644)];
        entries.extend(names.iter().map(|name| (name.as_str(), "{}", 0o644)));
        assert_eq!(
            PluginArchiveReceipt::inspect(&archive(&entries)?).is_ok(),
            count <= MAX_ENTRIES
        );
    }

    let repetitive = format!(r#"{{"value":"{}"}}"#, "x".repeat(32 * 1024));
    let compressed = archive_with(
        CompressionMethod::Deflated,
        &[
            ("plugin.json", MANIFEST, 0o644),
            ("large.json", &repetitive, 0o644),
        ],
    )?;
    assert!(PluginArchiveReceipt::inspect(&compressed).is_err());
    Ok(())
}

#[test]
fn business_context_must_select_a_packaged_ontology() -> Result<()> {
    let submission = |ontology_id: &str| {
        let manifest = serde_json::json!({
            "id": "fixture",
            "version": "1.0.0",
            "capabilities": [{
                "id": "fixture.algorithm.sample", "kind": "algorithm",
                "targets": ["pipeline"], "step_type": "algorithm",
                "name": "Sample", "description": "Count assets",
                "parameters_schema": {"type": "object"}
            }],
            "bindings": {"fixture.algorithm.sample": {
                "pipeline": "galadril_plugins.fixture.Factory"
            }},
            "ontologies": [{
                "id": "fixture.assets", "version": "1.0.0",
                "name": "Assets", "files": ["assets.gol"]
            }],
            "frontend": {"fixture.algorithm.sample": {
                "version": 1, "permission": "view", "actions": [],
                "entries": [{"id":"inventory","kind":"page","title":"Inventory"}],
                "business_context": {
                    "version": 1, "ontology_id": ontology_id, "roots": ["Asset"],
                    "documents": false, "max_nodes": 1
                }
            }}
        });
        archive(&[
            ("plugin.json", &manifest.to_string(), 0o644),
            (
                "assets.gol",
                r#"ontology fixture.assets version "1.0.0" { entity Asset { field title: String; } }"#,
                0o644,
            ),
        ])
    };
    PluginArchiveReceipt::inspect(&submission("fixture.assets")?)?;
    assert!(
        PluginArchiveReceipt::inspect(&submission("other.assets")?).is_err()
    );
    Ok(())
}
