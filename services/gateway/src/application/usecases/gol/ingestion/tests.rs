//! Projection and commit must interpret the exact same public fields.

use std::collections::BTreeMap;

use super::*;

#[test]
fn metadata_is_an_exact_set_and_cannot_override_trusted_fields() {
    let fields = [
        "filename",
        "media_type",
        "size",
        "sha256",
        "title",
        "custom.edition",
    ]
    .map(String::from);
    let mut supplied = BTreeMap::new();
    assert!(!matches_fields(&fields, &supplied));
    for field in ["title", "custom.edition"] {
        supplied.insert(String::from(field), String::from("result"));
    }
    assert!(matches_fields(&fields, &supplied));
    for reserved in [
        "filename",
        "media_type",
        "size",
        "sha256",
        "tenant",
        "author",
    ] {
        supplied.insert(String::from(reserved), String::from("override"));
        assert!(!matches_fields(&fields, &supplied));
        supplied.remove(reserved);
    }
}

#[test]
fn a_pin_cannot_be_upgraded_or_retargeted_under_the_same_name() {
    let mut request = Declaration::fixture("input.txt");
    request.pipeline_id = Some("p".into());
    request.revision_id = Some("initial".into());
    request.source_id = Some("in".into());
    assert!(selects(&request, "p", "initial", "in"));
    for (pipeline, revision, source) in [
        ("p", "new", "in"),
        ("q", "initial", "in"),
        ("p", "initial", "other"),
    ] {
        assert!(!selects(&request, pipeline, revision, source));
    }
}
