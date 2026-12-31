//! A legacy algorithm activation cannot approve a new frontend payload.

use std::collections::BTreeMap;

use anyhow::{Context, Result};
use serde_json::json;
use uuid::Uuid;

use super::{
    ActivationBinding, CapabilityActivation, CapabilityActivations,
    CapabilityState,
};
use crate::domain::capabilities::{
    ExecutableBinding, ExecutableCapabilityCatalog,
};

#[test]
fn legacy_pin_only_remains_valid_without_a_frontend() -> Result<()> {
    let id = "fixture.algorithm.render";
    let version = "1.0.0";
    let mut approval = json!({
        "capability_id": id,
        "capability_version": version,
        "capability_binding": {
            "artifact_sha256": "a".repeat(64), "projection_version": 1,
            "input_path": "data", "output_key": "output"
        }
    });
    let catalog = |approval: &serde_json::Value| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
            "capabilities": [approval]
        }))?)
    };
    let original = catalog(&approval)?;
    let original = original.for_tenant("tenant_a");
    let release = original
        .approvals
        .get(id)
        .and_then(|versions| versions.get(version))
        .context("Missing approved algorithm")?;
    let ExecutableBinding::Algorithm(algorithm) = &release.binding else {
        anyhow::bail!("Expected an approved algorithm");
    };
    let activation = CapabilityActivation {
        identity: None,
        revision: Uuid::new_v4(),
        binding: ActivationBinding::LegacyAlgorithm(algorithm.clone()),
        active: true,
        installation: None,
        dependency_pins: BTreeMap::new(),
    };
    let current = CapabilityActivations::from([(
        id.into(),
        BTreeMap::from([(version.into(), activation)]),
    )]);
    let decision = original.resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Active);
    assert!(decision.frontend_json.is_none());
    let identity = decision.identity.context("Missing legacy installation")?;
    assert_eq!(Some(identity.id), decision.revision);
    assert_eq!(identity.version, version);

    approval
        .as_object_mut()
        .context("Missing approval")?
        .insert(
            "frontend".into(),
            json!({
                "version": 1,
                "entries": [{"id":"configuration","kind":"settings","title":"Configure"}],
                "actions": [],
                "permission": "view"
            }),
        );
    let changed = catalog(&approval)?;
    let decision =
        changed
            .for_tenant("tenant_a")
            .resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Unapproved);
    assert!(decision.binding.is_none());
    assert!(decision.frontend_json.is_none());
    Ok(())
}

fn analytical_frontend() -> serde_json::Value {
    json!({
        "version":1,"permission":"view","actions":[],"entries":[],
        "analytics":{"visualizations":["chart"],"dashboards":[{
            "id":"analysis",
            "definition":{
                "version":1,"title":"Readings",
                "sources":[{"id":"obs","label":"Events","grain":"observation",
                    "input":{"kind":"events","fields":["region","reading"]}}],
                "fields":[{"id":"region","label":"Region","source":"obs","kind":"text"},
                          {"id":"reading","label":"Reading","source":"obs","kind":"decimal","unit":"m"}],
                "measures":[{"id":"avg","source":"obs","label":"Mean","field":"reading","op":"mean","unit":"m"}],
                "widgets":[{"id":"by_region","title":"By region","kind":"chart","rows":["region"],"columns":[],"measures":["avg"]}]
            }
        }]}
    })
}

fn approve(
    frontend: &serde_json::Value,
) -> Result<ExecutableCapabilityCatalog> {
    ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
        "capabilities": [{
            "capability_id":"fixture.algorithm.render","capability_version":"1.0.0",
            "capability_binding":{
                "artifact_sha256":"a".repeat(64),"projection_version":1,
                "input_path":"data","output_key":"output"
            },
            "frontend":frontend
        }]
    }))?)
}

fn digest(frontend: &serde_json::Value) -> Result<String> {
    let catalog = approve(frontend)?;
    let releases = catalog.for_tenant("tenant_a");
    let release = releases
        .approved_release("fixture.algorithm.render", "1.0.0")
        .context("Missing approval")?;
    let wire = release.frontend_json.as_ref().context("Missing frontend")?;
    assert_eq!(&serde_json::from_str::<serde_json::Value>(wire)?, frontend);
    Ok(release.digest_hex.clone())
}

#[test]
fn process_settings_are_pinned_to_a_declared_table_contract() -> Result<()> {
    let mut process = analytical_frontend();
    let dashboard = process
        .pointer_mut("/analytics/dashboards/0")
        .context("Missing dashboard")?;
    *dashboard
        .pointer_mut("/definition/sources/0/input")
        .context("Missing projection")? = json!({
        "kind":"pipeline","fields":["region=@table.steps.activity","reading=@table.steps.volume"]
    });
    dashboard.as_object_mut().context("Dashboard")?.insert("process".into(),json!({
        "method":"fixture.analysis.Flow","version":"1.0.0",
        "roles":[{"role":"event","field":"identifier","optional":false},{"role":"resource","field":"agent","optional":true}],
        "parameters":{"required":"A,B","wait_limit_ms":12,"no_rework":true},
        "transitions":[{"source":"A","target":"B"}]
    }));
    let approved = digest(&process)?;
    *process
        .pointer_mut(
            "/analytics/dashboards/0/process/parameters/wait_limit_ms",
        )
        .context("Wait")? = json!(13);
    assert_ne!(digest(&process)?, approved);
    for (path, replacement) in [
        ("method", json!("run()")),
        ("version", json!("latest")),
        ("roles/0/optional", json!(true)),
        ("roles/1/role", json!("event")),
        ("roles/1/field", json!("identifier")),
        ("roles", json!([])),
        ("parameters", json!({"expected":"A>B"})),
        ("parameters", json!({"X":null})),
        ("parameters", json!({"X":"data:query"})),
        ("parameters", json!({"X":9007199254740992_u64})),
        ("transitions/0/source", json!("A,C")),
        (
            "transitions",
            json!([{"source":"A","target":"B"},{"source":"A","target":"B"}]),
        ),
        ("transitions/0/target", json!("B".repeat(128))),
    ] {
        let mut invalid = process.clone();
        *invalid
            .pointer_mut(&format!("/analytics/dashboards/0/process/{path}"))
            .context("Missing process property")? = replacement;
        assert!(approve(&invalid).is_err(), "Rejected process {path}");
    }
    *process
        .pointer_mut("/analytics/dashboards/0/definition/sources/0/input")
        .context("Missing selector")? =
        json!({"kind":"events","fields":["region","reading"]});
    assert!(approve(&process).is_err());
    Ok(())
}

#[test]
fn approved_analytics_are_immutable_and_accept_only_unbound_templates()
-> Result<()> {
    let mut original = analytical_frontend();
    let initial = digest(&original)?;
    *original
        .pointer_mut("/analytics/dashboards/0/definition/title")
        .context("Missing title")? = json!("Edited");
    assert_ne!(digest(&original)?, initial);
    for (path, replacement) in [
        ("/visualizations", json!(["table"])),
        ("/visualizations", json!(["chart", "chart"])),
        ("/dashboards/0/id", json!("__proto__")),
        ("/dashboards/0/definition/title", json!("<script>")),
        (
            "/dashboards/0/definition/widgets/0/title",
            json!("https://example.test"),
        ),
        (
            "/dashboards/0/definition/widgets/0/measures",
            json!(["missing"]),
        ),
        (
            "/dashboards/0/definition/sources/0/input",
            json!({"kind":"events","fields":["region","reading"],"ids":["raw"]}),
        ),
        (
            "/dashboards/0/definition/sources/0/input",
            json!({"kind":"events","fields":["region","reading"],"query":"select 1"}),
        ),
    ] {
        let mut invalid = analytical_frontend();
        *invalid
            .pointer_mut(&format!("/analytics{path}"))
            .context("Invalid test path")? = replacement;
        assert!(approve(&invalid).is_err(), "Rejected {path}");
    }
    Ok(())
}

fn business_context() -> serde_json::Value {
    json!({
        "version": 1, "ontology_id": "fixture.assets", "roots": ["Asset"],
        "relations": ["Assignment"], "documents": true, "max_nodes": 12,
        "model_fields":{"Asset":["category"]},
        "vault": [{"slot":"token","kind":"credential","purposes":["service_use"]}]
    })
}

fn with_context(context: &serde_json::Value) -> serde_json::Value {
    json!({
        "version": 1,
        "entries": [{"id":"inventory","kind":"page","title":"Inventory"}],
        "actions": [], "permission": "view", "business_context": context
    })
}

fn approved_inventory(
    context: &serde_json::Value,
) -> Result<ExecutableCapabilityCatalog> {
    ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
        "capabilities": [{
            "capability_id": "fixture.algorithm.render", "capability_version": "1.0.0",
            "capability_binding": {
                "artifact_sha256": "a".repeat(64), "projection_version": 1,
                "input_path": "data", "output_key": "output"
            },
            "frontend": with_context(context)
        }]
    }))?)
}

#[test]
fn upgrade_preserves_slot_classification_and_disclosure_policy() -> Result<()>
{
    let source = approved_inventory(&business_context())?;
    let release = source
        .for_tenant("tenant_a")
        .approved_release("fixture.algorithm.render", "1.0.0")
        .context("Missing approval")?;
    for (field, value, allowed) in [
        ("/ontology_id", json!("fixture.foreign"), false),
        ("/vault", json!([]), false),
        ("/vault/0/kind", json!("private"), false),
        (
            "/vault/0/purposes",
            json!(["service_use", "human_read"]),
            false,
        ),
        (
            "/vault",
            json!([
                {"slot":"token","kind":"credential","purposes":["service_use"]},
                {"slot":"profile","kind":"private","purposes":["create"]}
            ]),
            true,
        ),
    ] {
        let mut context = business_context();
        *context
            .pointer_mut(field)
            .context("Missing fixture field")? = value;
        let target = approved_inventory(&context)?;
        let candidate = target
            .for_tenant("tenant_a")
            .approved_release("fixture.algorithm.render", "1.0.0")
            .context("Missing candidate")?;
        assert_eq!(
            candidate.accepts_data_from(release).is_ok(),
            allowed,
            "{field}"
        );
    }
    Ok(())
}

#[test]
fn business_context_is_bound_to_the_activated_release() -> Result<()> {
    let id = "fixture.algorithm.render";
    let version = "1.0.0";
    let approved = approved_inventory(&business_context())?;
    let releases = approved.for_tenant("tenant_a");
    let release = releases
        .approvals
        .get(id)
        .and_then(|versions| versions.get(version))
        .context("Missing approval")?;
    let activation = CapabilityActivation {
        identity: None,
        revision: Uuid::new_v4(),
        binding: ActivationBinding::Fingerprint {
            release_sha256: release.digest,
        },
        active: true,
        installation: None,
        dependency_pins: BTreeMap::new(),
    };
    let current = CapabilityActivations::from([(
        id.into(),
        BTreeMap::from([(version.into(), activation)]),
    )]);
    let decision = releases.resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Active);
    let descriptor = crate::domain::frontend::FrontendDescriptor::parse(
        decision
            .frontend_json
            .context("Missing frontend approval")?,
    )?;
    let context = descriptor.business_context().context("Missing context")?;
    assert_eq!(context.ontology_id, "fixture.assets");
    assert_eq!(
        context
            .vault
            .first()
            .context("Missing slot")?
            .retention_days,
        30
    );

    let mut changed = business_context();
    *changed
        .pointer_mut("/vault/0/purposes")
        .context("Missing purposes")? = json!(["model"]);
    let changed = approved_inventory(&changed)?;
    let decision =
        changed
            .for_tenant("tenant_a")
            .resolution(id, Some(version), &current);
    assert_eq!(decision.state, CapabilityState::Unapproved);
    assert!(decision.frontend_json.is_none());
    Ok(())
}

#[test]
fn import_rules_pin_a_single_local_digest_field() -> Result<()> {
    let source = json!({
        "capability_id": "fixture.input.collect", "version":"1.0.0",
        "symbol":"File", "target":"Asset"
    });
    let pinned = |field: &str| {
        json!({
            "capability_id": "fixture.input.collect", "version":"1.0.0",
            "symbol":"File", "target":"Asset", "source_digest_field":field
        })
    };
    let parse = |rules| {
        let mut context = business_context();
        context
            .as_object_mut()
            .context("Missing fixture")?
            .insert("document_imports".into(), rules);
        crate::domain::frontend::FrontendDescriptor::parse(
            &with_context(&context).to_string(),
        )
    };
    let descriptor = parse(json!([pinned("sha256")]))?;
    let rule = descriptor
        .business_context()
        .and_then(|c| c.document_imports.first())
        .context("Missing document import")?;
    assert_eq!(rule.source_digest_field.as_deref(), Some("sha256"));
    assert!(parse(json!([source, pinned("sha256")])).is_err());
    for name in ["", "nested.field", &"x".repeat(129)] {
        assert!(parse(json!([pinned(name)])).is_err());
    }
    Ok(())
}

#[test]
fn model_questions_bind_one_reviewed_proposition_per_alias() -> Result<()> {
    let parse = |questions: serde_json::Value| {
        let mut context = business_context();
        context
            .as_object_mut()
            .context("Missing fixture")?
            .insert("model_questions".into(), questions);
        crate::domain::frontend::FrontendDescriptor::parse(
            &with_context(&context).to_string(),
        )
    };
    let question = json!({"root":"Asset","name":"canReach","program":"Paths",
        "predicate":"Reach","arguments":["A","C"]});
    parse(json!([question]))?;
    assert!(parse(json!([question, question])).is_err());
    for (field, invalid) in [
        ("root", json!("Assignment")),
        ("name", json!("token")),
        ("name", json!("category")),
        ("arguments", json!([])),
        ("arguments", json!(["A.B"])),
        ("proof", json!("opaque")),
    ] {
        let mut changed = question.clone();
        changed
            .as_object_mut()
            .context("Missing proposition")?
            .insert(field.into(), invalid);
        assert!(parse(json!([changed])).is_err(), "{field}");
    }
    Ok(())
}

#[test]
fn business_context_rejects_unscoped_or_ambiguous_declarations() -> Result<()>
{
    for (path, invalid) in [
        ("/version", json!(true)),
        ("/ontology_id", json!("bad..module")),
        ("/roots", json!([])),
        ("/roots", json!(["Asset", "Asset"])),
        ("/model_fields", json!({"Assignment":["category"]})),
        ("/model_fields", json!({"Asset":["category","category"]})),
        ("/model_fields", json!({"Asset":["token"]})),
        ("/model_fields", json!({"Asset":["actorId"]})),
        ("/model_fields", json!({"Asset":["tenant_id"]})),
        ("/model_fields", json!({"Asset":[]})),
        ("/relations", json!(["Asset"])),
        ("/relations", json!(["foreign.Assignment"])),
        ("/documents", json!(1)),
        ("/max_nodes", json!(0)),
        ("/max_nodes", json!(65)),
        ("/vault/0/slot", json!("tenant_id")),
        ("/vault/0/kind", json!("unknown")),
        ("/vault/0/purposes", json!([])),
        ("/vault/0/purposes", json!(["export", "export"])),
        ("/vault/0/purposes", json!(["unknown"])),
        (
            "/vault/0",
            json!({"slot":"token","kind":"secret","purposes":["create"],"retention_days":366}),
        ),
        (
            "/vault/0",
            json!({"slot":"token","kind":"secret","purposes":["create"],"value":"forbidden"}),
        ),
    ] {
        let mut context = business_context();
        *context.pointer_mut(path).context("Missing fixture field")? = invalid;
        assert!(
            crate::domain::frontend::FrontendDescriptor::parse(
                &with_context(&context).to_string()
            )
            .is_err(),
            "{path}"
        );
    }
    Ok(())
}

#[test]
fn shared_context_requires_one_reviewed_package_and_owner_release()
-> Result<()> {
    let entry = |id: &str,
                 plugin: &str,
                 version: &str,
                 digest: Option<String>| {
        json!({
            "capability_id":id, "capability_version":"1.0.0",
            "capability_binding":{"artifact_sha256":"a".repeat(64),"projection_version":1,"input_path":"data","output_key":"output"},
            "frontend": with_context(&business_context()),
            "ontology_binding":{"ontology_id":"fixture.assets","origin":{"plugin_id":plugin,"plugin_version":"1.0.0","package_version":version},"source_sha256":digest}
        })
    };
    let owner = entry(
        "producer.algorithm.count",
        "producer",
        "2",
        Some("a".repeat(64)),
    );
    let consumer = |version: &str| -> Result<serde_json::Value> {
        let mut item =
            entry("viewer.algorithm.count", "producer", version, None);
        item.as_object_mut().context("Missing approval")?.insert("marketplace".into(),json!({
            "name":"Viewer","publisher":"Vendor","origin":"official","description":"Show assets",
            "installation":{"version":1,"inputs":[],"outputs":[],"dependencies":[{"capabilityId":"producer.algorithm.count","version":"1.0.0"}]}
        }));
        Ok(item)
    };
    let parse = |releases: serde_json::Value| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
            &json!({"capabilities":releases}),
        )?)
    };
    let valid = consumer("2")?;
    let catalog = parse(json!([owner, valid]))?;
    let publisher = catalog
        .for_tenant("tenant_a")
        .ontology_owner("viewer.algorithm.count", "1.0.0")?
        .context("Missing publisher")?;
    let mut record: crate::domain::state::GolSourceRecord =
        serde_json::from_value(json!({
            "ontology_id":"fixture.assets","display_name":"Assets","source_digest":"a".repeat(64),
            "paths":["files.gol"],"declared_modules":[],"author":"publisher","created_at_ms":0,"updated_at_ms":0
        }))?;
    assert!(publisher.admits(&record));
    let releases = catalog.for_tenant("tenant_a");
    let id = "producer.algorithm.count";
    let release = releases
        .approved_release(id, "1.0.0")
        .context("Missing publisher")?;
    let revision = Uuid::new_v4();
    let activation = CapabilityActivation {
        identity: None,
        revision,
        binding: ActivationBinding::Fingerprint {
            release_sha256: release.digest,
        },
        active: true,
        installation: None,
        dependency_pins: BTreeMap::new(),
    };
    let current = CapabilityActivations::from([(
        id.into(),
        BTreeMap::from([("1.0.0".into(), activation)]),
    )]);
    let listed = |source: &crate::domain::state::GolSourceRecord| {
        let mut row = releases.resolution(id, Some("1.0.0"), &current);
        row.require_publication(
            publisher.admits(source).then(|| "a".repeat(32)),
        );
        row
    };
    assert_eq!(listed(&record).state, CapabilityState::Active);
    record.source_digest = "b".repeat(64);
    assert!(!publisher.admits(&record));
    let stale = listed(&record);
    assert_eq!(stale.state, CapabilityState::Revoked);
    assert!(stale.binding.is_none() && stale.frontend_json.is_none());
    assert_eq!(stale.revision, Some(revision));
    record.source_digest = "a".repeat(64);
    assert_eq!(listed(&record).state, CapabilityState::Active);
    record.origin = Some(crate::domain::gol::GolPackageOrigin {
        plugin_id: "shadow".into(),
        plugin_version: "1.0.0".into(),
        package_version: "2".into(),
    });
    assert!(!publisher.admits(&record));

    assert!(parse(json!([valid])).is_err());
    let mismatch = consumer("3")?;
    assert!(parse(json!([owner, mismatch])).is_err());
    let mut unpinned = valid;
    unpinned
        .as_object_mut()
        .context("Missing approval")?
        .remove("ontology_binding");
    assert!(parse(json!([owner, unpinned])).is_err());
    let shadow =
        entry("other.algorithm.count", "other", "2", Some("b".repeat(64)));
    assert!(parse(json!([owner, shadow])).is_err());
    Ok(())
}

#[test]
fn inert_archive_retains_exact_external_context_for_review() -> Result<()> {
    use crate::domain::plugin_manifest::validate_manifest;
    let id = "viewer.algorithm.count";
    let manifest = |requires: serde_json::Value| {
        json!({
        "id":"viewer","version":"1","requires":requires,
        "ontology_dependencies":{"fixture.assets":{"plugin_id":"producer","version":"2"}},
        "capabilities":[{
            "id":id,"kind":"algorithm","targets":["pipeline"],"name":"Count",
            "step_type":"algorithm","description":"Show assets","parameters_schema":{"type":"object"}
        }],
        "bindings":{(id):{"pipeline":"galadril_plugins.viewer.factories.Count"}},
        "frontend":{(id):with_context(&business_context())}
    }).to_string()
    };
    let files = BTreeMap::new();
    assert!(validate_manifest(&manifest(json!({})), &files).is_err());
    let mut declared: serde_json::Value =
        serde_json::from_str(&manifest(json!({"producer":"1.0.0"})))?;
    let item = json!({"slot":"documents","pipeline_id":"pipeline","source_id":"input"});
    let entries = declared.as_object_mut().context("manifest")?;
    entries.insert("ingestion_requirements".to_owned(), json!([item, item]));
    assert!(validate_manifest(&declared.to_string(), &files).is_err());
    *declared
        .get_mut("ingestion_requirements")
        .context("requirements")? = json!([item]);
    let receipt = validate_manifest(&declared.to_string(), &files)?;
    let external = receipt
        .external_contexts
        .get(id)
        .context("Missing submission pin")?;
    assert_eq!(
        serde_json::to_value(external)?,
        json!({
            "ontology_id":"fixture.assets",
            "origin":{"plugin_id":"producer","plugin_version":"1.0.0","package_version":"2"}
        })
    );
    Ok(())
}

#[test]
fn study_runs_are_bounded_data_aligned_to_distinct_periods() {
    use crate::domain::frontend::FrontendDescriptor;

    let text = json!({"en":"Rain","fr":"Pluie"});
    let descriptor = |values: serde_json::Value| {
        FrontendDescriptor::parse(&json!({
            "version":1,"permission":"view","actions":[],
            "entries":[{"kind":"page","id":"station","title":"Station",
                "studies":[{"id":"weather","title":text,"context":text,
                    "assumptions":text,"uncertainty":text,"unit":text,
                    "source":text,"periods":["A","B"],
                    "runs":[{"id":"dry","name":text,"values":values,"note":text}]}]}]
        }).to_string())
    };
    assert!(descriptor(json!([0, 1.5])).is_ok());
    for invalid in [
        json!([1]),
        json!([0, null]),
        json!([1, "2"]),
        json!([0, 1, 2]),
    ] {
        assert!(descriptor(invalid).is_err());
    }
}
