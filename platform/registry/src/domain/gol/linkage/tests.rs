//! Independent fixtures for operator-supplied executable projections.

use galadril_ontology::Classification;
use serde_json::json;

use super::*;
use crate::domain::capabilities::ExecutableCapabilityCatalog;

const ID: &str = "capture.algorithm.read";
const NEXT: &str = "report.algorithm.write";
const VERSION: &str = "1.0.0";
const PLAN: &str = r#"
    plugin capture version "1.0.0";
    plugin report version "1.0.0";
    source data.raw: i64 version "1.0.0" label Public requires transfer;
    port algorithm_results.reading: i64 version "1.0.0" label Public requires transfer;
    port algorithm_results.status: i64 version "1.0.0" label Public requires transfer;
    action capture.read uses capture.algorithm.read at kafka for pipeline_dispatch label Public requires transfer;
    action report.write uses report.algorithm.write at kafka for pipeline_dispatch label Public requires transfer;
    read capture.read from data.raw as i64 version "1.0.0";
    write capture.read to algorithm_results.reading as i64 version "1.0.0";
    read report.write from data.raw as i64 version "1.0.0";
    write report.write to algorithm_results.status as i64 version "1.0.0";
    pipeline capture_report = capture.read -> report.write;
"#;

fn catalog(digest: &str, parent: &str) -> Result<ExecutableCapabilityCatalog> {
    projection_catalog(digest, parent, 1, "data.raw")
}

fn projection_catalog(
    digest: &str,
    parent: &str,
    version: u8,
    input: &str,
) -> Result<ExecutableCapabilityCatalog> {
    let release = |id: &str, field: &str| {
        let path = if id == NEXT { input } else { "data.raw" };
        json!({
            "capability_id":id,"capability_version":VERSION,
            "composition_binding":{"ontology_id":"sensor", "source_sha256":digest},
            "capability_binding":{
                "artifact_sha256":"a".repeat(64),"projection_version":version,
                "input_path":path,"output_key":field
            }
        })
    };
    let mut second = release(NEXT, "status");
    let metadata = json!({
        "name":"Test","description":"Example","publisher":"Test","origin":"official",
        "installation":{"version":1,"inputs":[],"outputs":[],"dependencies":[{"capabilityId":parent,"version":VERSION}]}
    });
    second
        .as_object_mut()
        .context("missing approval")?
        .insert("marketplace".into(), metadata);
    ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
        &json!({"capabilities":[release(ID,"reading"),second]}),
    )?)
}

fn check(catalog: &ExecutableCapabilityCatalog, body: &str) -> Result<()> {
    let releases = catalog.for_tenant("tenant_a");
    let binding = releases
        .composition_binding(ID, VERSION)
        .context("unknown binding")?;
    let schema = galadril_ontology::shapes::Schema::compile(
        r#"module sensor version "1.0.0"; refine Small = i64[0..10];"#,
    )?;
    let plan = Plan::compile(body, Some(&schema))?;
    releases.verify_plan(
        binding,
        &plan,
        &plan,
        &Flow::new(Classification::Public),
        "transfer",
    )
}

#[test]
fn operator_release_commits_the_entire_reviewed_source() -> Result<()> {
    let first = catalog(&"1".repeat(64), ID)?;
    let next = catalog(&"2".repeat(64), ID)?;
    let fingerprint = |catalog: &ExecutableCapabilityCatalog| {
        catalog
            .for_tenant("tenant_a")
            .approved_release(ID, VERSION)
            .map(|release| release.digest)
    };
    assert_ne!(fingerprint(&first), fingerprint(&next));
    for malformed in [
        String::new(),
        "a".repeat(63),
        "A".repeat(64),
        "g".repeat(64),
    ] {
        assert!(catalog(&malformed, ID).is_err());
    }
    Ok(())
}

#[test]
fn valid_plans_must_also_match_the_installed_capability_contract() -> Result<()>
{
    let approvals = catalog(&"a".repeat(64), ID)?;
    check(&approvals, PLAN)?;
    assert!(check(&catalog(&"a".repeat(64), "capture.other")?, PLAN).is_err());
    for (from, to) in [
        ("data.raw", "data.other"),
        ("algorithm_results.reading", "algorithm_results.foreign"),
        ("at kafka", "at browser"),
        ("for pipeline_dispatch", "for report"),
        ("requires transfer", "requires read"),
        ("capture.algorithm.read", "capture.algorithm.other"),
        (
            "plugin capture version \"1.0.0\"",
            "plugin capture version \"2.0.0\"",
        ),
        ("i64 version \"1.0.0\"", "i64 version \"2.0.0\""),
        ("label Public", "label Internal"),
    ] {
        let alternate = PLAN.replace(from, to);
        Plan::compile(&alternate, None)?;
        assert!(
            check(&approvals, &alternate).is_err(),
            "{from} must be pinned"
        );
    }
    Ok(())
}

#[test]
fn only_the_exact_two_step_control_graph_can_dispatch() -> Result<()> {
    let deployments = catalog(&"b".repeat(64), ID)?;
    let catalog = deployments.for_tenant("tenant_a");
    let plan = Plan::compile(PLAN, None)?;
    let step = |id: &str, name: &str, edges: &[&str]| {
        json!({
            "step":name,"type":"algorithm","capability_id":id,"capability_version":VERSION,"input_from":edges
        })
    };
    let edges: &[&[&str]] = &[
        &[],
        &["source"],
        &["A"],
        &["B"],
        &["A", "A"],
        &["source", "A"],
    ];
    for first in edges {
        for second in edges {
            let pipeline = json!({"sources":[{"id":"source"}],"pipeline":[step(ID,"A",first),step(NEXT,"B",second)]});
            let exact = *first == ["source"] && *second == ["A"];
            assert_eq!(
                verify_graph(&plan, &pipeline, catalog).is_ok(),
                exact,
                "{first:?} -> {second:?}"
            );
        }
    }
    for nodes in [
        vec![step(ID, "A", &["source"])],
        vec![
            step(ID, "A", &["source"]),
            step(NEXT, "B", &["A"]),
            json!({"step":"leak","type":"sink","input_from":["B"]}),
        ],
        vec![step(ID, "A", &["source"]), step(ID, "B", &["source"])],
        vec![
            step(ID, "A", &["source"]),
            step("other.algorithm", "B", &["A"]),
        ],
    ] {
        let pipeline = json!({"sources":[{"id":"source"}],"pipeline":nodes});
        assert!(verify_graph(&plan, &pipeline, catalog).is_err());
    }
    Ok(())
}

#[test]
fn unsupported_effect_selectors_never_reach_a_worker() -> Result<()> {
    let pin = CompositionBinding {
        ontology_id: "sensor".into(),
        source_sha256: "a".repeat(64),
    };
    let publication = PublishedPlan {
        anchor: "sensor::Sample".into(),
        generation: "g".into(),
        revision: "r".into(),
    };
    let binding = GolBindingRecord {
        pipeline_id: "pipe".into(),
        block_id: "scan".into(),
        symbols: vec![publication.anchor.clone()],
        ontology_id: "sensor".into(),
        generation: "g".into(),
        source_revision: "r".into(),
        updated_at_ms: 0,
    };
    let block =
        |params: Value| json!({"ontology_required":true,"params":params});
    publication.verify_block(
        &pin,
        &block(json!({"gol_transfer_symbol_key":"sensor::Sample"})),
        &binding,
    )?;
    publication.verify_block(
        &pin,
        &block(json!({"gol_transfer_symbol_key":"sensor::Sample","trigger":"manual","cron":null,"retry_policy":{"max_retries":0,"delay_seconds":5.0}})),
        &binding,
    )?;
    for invalid in [
        json!({"gol_transfer_symbol_key":"sensor::Sample","trigger":"cron"}),
        json!({"gol_transfer_symbol_key":"sensor::Sample","retry_policy":{"max_retries":1}}),
        json!({"gol_transfer_symbol_key":"sensor::Other"}),
        json!({"gol_transfer_symbol_key":"sensor::Sample","direct":"hidden input"}),
        json!({"gol_transfer_symbol_key":"sensor::Sample","gol_symbol_key":"other::Secret"}),
    ] {
        assert!(
            publication
                .verify_block(&pin, &block(invalid), &binding)
                .is_err()
        );
    }
    Ok(())
}

#[test]
fn replacing_a_composed_release_cannot_strip_the_contract() -> Result<()> {
    let source = catalog(&"1".repeat(64), ID)?;
    let source = source
        .for_tenant("tenant_a")
        .approved_release(ID, VERSION)
        .context("missing composed release")?;
    let unbound = ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
        &json!({"capabilities":[{
            "capability_id":ID,"capability_version":"2.0.0",
            "capability_binding":{
                "artifact_sha256":"a".repeat(64),"projection_version":1,
                "input_path":"data.raw","output_key":"reading"
            }
        }]}),
    )?)?;
    let target = unbound
        .for_tenant("tenant_a")
        .approved_release(ID, "2.0.0")
        .context("missing target")?;
    assert!(target.accepts_data_from(source).is_err());
    Ok(())
}

#[test]
fn explicit_null_cannot_disable_composition() -> Result<()> {
    let bad = json!({"capabilities":[{
        "capability_id":ID,"capability_version":VERSION,
        "composition_binding":null,
        "capability_binding":{
            "artifact_sha256":"a".repeat(64),"projection_version":1,
            "input_path":"data.raw","output_key":"reading"
        }
    }]});
    assert!(
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&bad)?)
            .is_err()
    );
    Ok(())
}

#[test]
fn canonical_type_pin_and_ordered_endpoint_vector_are_stable() -> Result<()> {
    use sha2::{Digest, Sha256};

    use crate::domain::gol::projection::ProjectionApproval;
    let compile = |name: &str| {
        serde_json::from_value::<ProjectionApproval>(json!({
            "schema":r#"module m version "1.0.0"; record Box { y: bool; x: A; } refine A = i64[-1..1];"#,
            "input_port":name,"read":"Box","write":"Box","output_port":"Box"
        }))
    };
    let approved = compile("Box")?
        .compile()
        .context("missing compiled profile")?;
    let mut frozen = b"GOLT\x01\0\0\0\x43".to_vec();
    frozen.extend_from_slice(br#"module m version"1.0.0";refine A=i64[-1..1];record Box{x:A;y:bool;}"#);
    let mut expected = Sha256::new();
    expected.update(b"galadril.gol.projection.v2\0");
    expected.update(Sha256::digest(frozen));
    expected.update(b"Box\0Box\0Box\0Box\0");
    assert_eq!(approved.pin(), format!("{:x}", expected.finalize()));
    assert!(compile("Missing")?.compile().is_none());
    let valid = json!({"type":"Box","fields":{"y":true,"x":1}});
    assert!(approved.accepts_input(&valid));
    assert!(approved.accepts_output(&valid));
    for rejected in [
        json!({"type":"Box","fields":{"x":2,"y":true}}),
        json!({"type":"Box","fields":{"x":0}}),
        json!({"type":"Box","fields":{"x":0,"y":false,"z":"extra"}}),
        json!({"type":"Other","fields":{"x":0,"y":false}}),
    ] {
        assert!(!approved.accepts_input(&rejected));
        assert!(!approved.accepts_output(&rejected));
    }
    Ok(())
}

#[test]
fn parent_output_requires_the_exact_typed_installation() -> Result<()> {
    let digest = "a".repeat(64);
    let input = "algorithm_results.reading";
    let body = PLAN
        .replace(
            "read report.write from data.raw",
            "read report.write from algorithm_results.reading",
        )
        .replace(r#"i64 version "1.0.0""#, r#"i64 version "2.0.0""#);
    let catalog = projection_catalog(&digest, ID, 2, input)?;
    check(&catalog, &body)?;
    assert!(check(&catalog, PLAN).is_err());
    assert!(
        check(
            &projection_catalog(&digest, "capture.other", 2, input)?,
            &body
        )
        .is_err()
    );
    assert!(projection_catalog(&digest, ID, 1, input).is_err());
    for path in [
        "algorithm_results",
        "algorithm_results.reading.extra",
        "algorithm_results.",
        "algorithm_results.reading[0]",
        "record.algorithm_results.reading",
    ] {
        assert!(projection_catalog(&digest, ID, 2, path).is_err());
    }
    let external = body.replace("read report.write from algorithm_results.reading", "source algorithm_results.foreign: i64 version \"2.0.0\" label Public requires transfer; read report.write from algorithm_results.foreign");
    let foreign =
        projection_catalog(&digest, ID, 2, "algorithm_results.foreign")?;
    assert!(check(&foreign, &external).is_err());
    Ok(())
}

#[test]
fn approval_grammar_separates_parent_results_and_legacy_sources() -> Result<()>
{
    use crate::domain::gol::projection::valid_algorithm_projection as valid;
    for version in [1, 2] {
        assert!(valid(version, "data", "output"));
        assert!(valid(version, "data.a.b.c.d.e.f.g", "output"));
        assert!(valid(version, "record.raw_payload.field", "output"));
        for malformed in [
            "data.",
            "data.a.b.c.d.e.f.g.h",
            "record.raw_payload",
            "record.storage_path",
            "record.raw_payload.01",
            "algorithm_results.output",
        ] {
            assert!(!valid(version, malformed, "output"));
        }
    }
    assert!(valid(2, "algorithm_results.first", "second"));
    assert!(!valid(2, "algorithm_results.second", "second"));
    assert!(!valid(2, "algorithm_results.first.raw", "second"));
    for version in [0, 3, 257] {
        assert!(!valid(version, "data", "output"));
    }
    for path in ["data.raw", "algorithm_results.value"] {
        let doc = json!({"capabilities":[{
            "capability_id":NEXT, "capability_version":VERSION,
            "capability_binding":{
                "artifact_sha256":"a".repeat(64),"projection_version":2,
                "input_path":path,"output_key":"status"
            }
        }]});
        assert!(
            ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&doc)?)
                .is_err()
        );
    }
    Ok(())
}
