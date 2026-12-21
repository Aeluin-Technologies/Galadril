//! Boundary checks independent of a running Registry or worker.

mod management;
mod worker;

use galadril_registry::domain::ingestion::{
    IngestionContract, IngestionFormat,
};

use super::*;
use crate::domain::upload::Route;

fn spec() -> SourceSpec {
    SourceSpec {
        connector: "http".into(),
        catalog_version: "camel-4.18.5-kamelets-4.18.3-v1".into(),
        connection: "inbox".into(),
        selection: "inbox".into(),
        interval_seconds: 60,
        group: "default".into(),
        pipeline_id: "docs".into(),
        revision_id: "a".repeat(32),
        source_id: "documents".into(),
        ontology_id: "case".into(),
        symbol_key: "case::Document".into(),
        file_name: "document.txt".into(),
        media_type: "text/plain".into(),
        classification: "internal".into(),
        purpose: "review".into(),
        retention_days: 1,
    }
}

fn destination(s: &SourceSpec) -> Destination {
    Destination {
        group: Some(s.group.clone()),
        capability_id: None,
        capability_version: None,
        contract: IngestionContract {
            destination: "documents".into(),
            ontology_id: s.ontology_id.clone(),
            symbol_key: s.symbol_key.clone(),
            formats: vec![IngestionFormat {
                media_type: s.media_type.clone(),
                extensions: vec!["txt".into()],
            }],
            max_bytes: 4096,
            metadata: vec!["filename".into()],
            effects: Vec::new(),
            model_requirements: Vec::new(),
        },
        route: Some(Route {
            pipeline_id: s.pipeline_id.clone(),
            revision_id: s.revision_id.clone(),
            source_id: s.source_id.clone(),
            ontology_id: s.ontology_id.clone(),
            symbol_key: s.symbol_key.clone(),
            generation: "live".into(),
            source_revision: "approved".into(),
            block_id: "entry".into(),
            fingerprint: "a".repeat(64),
            attach_only: false,
            capability_id: None,
            capability_version: None,
        }),
    }
}

#[test]
fn acquisition_requires_a_unique_exact_live_pin() {
    let source = spec();
    assert!(matches_pin(&source, &destination(&source)));
    for change in [
        |s: &mut SourceSpec| s.group.push('x'),
        |s: &mut SourceSpec| s.pipeline_id.push('x'),
        |s: &mut SourceSpec| s.revision_id.push('x'),
        |s: &mut SourceSpec| s.source_id.push('x'),
        |s: &mut SourceSpec| s.ontology_id.push('x'),
        |s: &mut SourceSpec| s.symbol_key.push('x'),
        |s: &mut SourceSpec| s.file_name.push('x'),
        |s: &mut SourceSpec| s.media_type.push('x'),
    ] {
        let mut candidate = source.clone();
        change(&mut candidate);
        assert!(!matches_pin(&candidate, &destination(&source)));
    }
    let mut extra = destination(&source);
    extra.contract.metadata.push("title".into());
    assert!(!matches_pin(&source, &extra));
    let mut document = destination(&source);
    document.route = None;
    assert!(!matches_pin(&source, &document));
}

#[test]
fn acquisition_rejects_configuration_smuggling() {
    for name in [
        "test", "revoke", "activate", "delete", "suspend", "validate",
    ] {
        assert!(Operation::parse(name, Some(spec())).is_err());
    }
    for name in ["", "create", "update", "Test", "probe", "active", "retry"] {
        assert!(Operation::parse(name, None).is_err());
    }
    assert!(matches!(
        Operation::parse("test", None),
        Ok(Operation::Test)
    ));
    assert_eq!(safe_status("s3://secret"), "unavailable");
}

#[test]
fn acquisition_never_replays_browser_facts() {
    let first = background();
    assert!(!first.mfa_verified && !first.internal_device);
    assert!(first.role.is_none() && first.trace_id.is_none());
    assert!((0..24).contains(&first.hour_utc));
    assert_ne!(first.request_id, background().request_id);
}
