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

#[test]
fn full_catalog_supports_discovery_but_cannot_prove_a_unique_destination()
-> Result<()> {
    let automatic = Declaration::fixture("input.txt");
    let page = vec![Pipeline::default(); 100];
    let discovery = Lookup::for_request(None)?;
    assert_eq!(discovery.checked(page.clone())?.len(), 100);
    let inferred = Lookup::for_request(Some(&automatic))?;
    assert!(inferred.checked(page).is_err());
    assert_eq!(inferred.checked(vec![Pipeline::default(); 99])?.len(), 99);
    assert!(discovery.checked(vec![Pipeline::default(); 101]).is_err());
    Ok(())
}

#[test]
fn full_catalog_accepts_only_an_exact_unique_pin_inside_the_page() -> Result<()>
{
    let mut request = Declaration::fixture("input.txt");
    request.pipeline_id = Some("selected".into());
    request.revision_id = Some("approved".into());
    assert!(Lookup::for_request(Some(&request)).is_err());
    request.source_id = Some("records".into());
    let lookup = Lookup::for_request(Some(&request))?;
    let publication = Pipeline {
        pipeline_id: "selected".into(),
        head_revision_id: "approved".into(),
        ..Pipeline::default()
    };
    assert!(lookup.checked(Vec::new()).is_err());
    assert!(lookup.checked(vec![publication.clone(); 2]).is_err());
    for stale in [
        Pipeline {
            head_revision_id: "changed".into(),
            ..publication.clone()
        },
        Pipeline {
            pipeline_id: "other".into(),
            ..publication.clone()
        },
        Pipeline {
            deleted_at_ms: Some(1),
            ..publication.clone()
        },
    ] {
        assert!(lookup.checked(vec![stale]).is_err());
    }
    let mut page: Vec<_> = (0..99)
        .map(|i| Pipeline {
            pipeline_id: format!("pipeline_{i}"),
            head_revision_id: "approved".into(),
            ..Pipeline::default()
        })
        .collect();
    page.push(publication.clone());
    assert_eq!(lookup.checked(page.clone())?, vec![publication]);
    page.push(Pipeline::default());
    assert!(lookup.checked(page).is_err());
    Ok(())
}
