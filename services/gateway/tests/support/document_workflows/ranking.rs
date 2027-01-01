use super::workflow_tests::graph_hit;
use super::*;
#[test]
fn ranker_preserves_selected_order_and_publishes_scores() -> Result<()> {
    let mut hits = vec![graph_hit("a"), graph_hit("b"), graph_hit("c")];
    let ranked: Ranked = serde_json::from_value(json!({
        "passages": [
            { "id": "c", "score": 0.75, "graph_score": 0.5 },
            { "id": "a", "score": 0.25, "graph_score": null },
        ],
        "warnings": ["fixture-warning"],
        "reranker_profile": "fixture-profile",
        "engine": "fixture-engine",
    }))?;
    assert!(valid_ranking(&ranked, &hits));
    let mut warnings = Vec::new();

    let ranking = ranked.apply_to(&mut hits, &mut warnings)?;

    let scores = hits
        .iter()
        .map(|hit| (hit.unit_id.as_str(), hit.relevance, hit.graph_score))
        .collect::<Vec<_>>();
    assert_eq!(
        scores,
        [("c", Some(0.75), Some(0.5)), ("a", Some(0.25), None)]
    );
    assert_eq!(ranking.profile.as_deref(), Some("fixture-profile"));
    assert_eq!(ranking.engine, "fixture-engine");
    assert_eq!(warnings, ["fixture-warning"]);
    Ok(())
}

#[test]
fn ranking_rejects_a_candidate_outside_the_request_window() -> Result<()> {
    let hits = (0..=256)
        .map(|index| graph_hit(&format!("bounded-{index:03}")))
        .collect::<Vec<_>>();
    let ranked: Ranked = serde_json::from_value(json!({
        "passages": [{ "id": "bounded-256", "score": 0.75 }],
        "warnings": [],
        "reranker_profile": "fixture",
    }))?;

    assert!(!valid_ranking(&ranked, &hits));
    Ok(())
}

#[test]
fn ranking_applies_the_submitted_instance_of_a_passage() -> Result<()> {
    let mut hits = (0..256)
        .map(|index| graph_hit(&format!("bounded-{index:03}")))
        .collect::<Vec<_>>();
    let mut duplicate = graph_hit("bounded-000");
    duplicate.text = "outside the window".into();
    hits.push(duplicate);
    let ranked: Ranked = serde_json::from_value(json!({
        "passages": [{ "id": "bounded-000", "score": 0.75 }],
        "warnings": [],
        "reranker_profile": "fixture",
    }))?;
    assert!(valid_ranking(&ranked, &hits));

    ranked.apply_to(&mut hits, &mut Vec::new())?;

    assert_eq!(hits.len(), 1);
    assert_eq!(
        hits.first().map(|hit| hit.text.as_str()),
        Some("bounded-000")
    );
    Ok(())
}

#[test]
fn graph_scope_revalidation_preserves_policy_context() {
    let original = GraphLink {
        passage_id: "passage".into(),
        entity_id: "entity".into(),
        event_id: "event".into(),
        state_type: Some("legal".into()),
    };
    assert!(graph_scope_matches(
        std::slice::from_ref(&original),
        std::slice::from_ref(&original)
    ));
    let mut changed = original.clone();
    changed.state_type = Some("restricted".into());
    assert!(!graph_scope_matches(
        std::slice::from_ref(&original),
        &[changed]
    ));
    assert!(!graph_scope_matches(&[original], &[]));
}

#[test]
fn fusion_uses_ranks_instead_of_incompatible_backend_scores() {
    let fused = fuse(&["a".into(), "b".into()], &["b".into(), "c".into()]);
    assert!(fused.get("b") > fused.get("a"));
    assert_eq!(fused.len(), 3);
}

#[test]
fn evidence_identity_tracks_the_source_revision_and_location() {
    assert_ne!(
        unit_id("file", "checksum-a", 0, 10, "proof"),
        unit_id("file", "checksum-b", 0, 10, "proof")
    );
    assert_ne!(
        unit_id("file", "checksum-a", 0, 10, "proof"),
        unit_id("file", "checksum-a", 1, 11, "proof")
    );
    assert_ne!(
        unit_id("file", "checksum", 1, 0, "first"),
        unit_id("file", "checksum", 1, 0, "other")
    );
}
#[test]
fn unknown_ranked_evidence_is_rejected_before_mutating_candidates()
-> Result<()> {
    let ranked: Ranked = serde_json::from_value(
        json!({"passages":[{"id":"invented","score":0.8,"graph_score":null}],"warnings":[],"reranker_profile":null}),
    )?;
    assert!(!valid_ranking(&ranked, &[]));
    Ok(())
}

#[test]
fn visual_inputs_follow_passages_but_not_extracted_facts() {
    assert_eq!(
        image_slots(2, Some("pixels")),
        vec![Some("pixels"), None, None]
    );
    assert!(image_slots(2, None).is_empty());
}

#[test]
fn private_pages_keep_diversity_then_fill_remaining_places() -> Result<()> {
    for limit in 1..=20 {
        let mut input =
            SearchInput::parse(json!({"query":"note","limit":limit}))?;
        let original: Vec<_> = ["a", "a", "a", "a", "b", "c", "b", "c", "c"]
            .into_iter()
            .enumerate()
            .map(|(index, source)| {
                let mut hit = graph_hit(&index.to_string());
                hit.source_id = source.to_owned();
                hit
            })
            .collect();
        let mut public = original.clone();
        input.select_page(&mut public);
        let mut expected = vec!["0", "1", "4", "5", "6", "7"];
        assert!(
            public
                .iter()
                .map(|hit| hit.unit_id.as_str())
                .eq(expected.iter().copied().take(limit))
        );
        input.restrict_to_private_project();
        let mut private = original.clone();
        input.select_page(&mut private);
        expected.extend(["2", "3", "8"]);
        assert!(
            private
                .iter()
                .map(|hit| hit.unit_id.as_str())
                .eq(expected.iter().copied().take(limit))
        );
        let mut single: Vec<_> = original
            .into_iter()
            .filter(|hit| hit.source_id == "a")
            .collect();
        input.select_page(&mut single);
        assert!(
            single.iter().map(|hit| hit.unit_id.as_str()).eq([
                "0", "1", "2", "3"
            ]
            .into_iter()
            .take(limit))
        );
    }
    assert!(
        SearchInput::parse(json!({"query":"note","privateProject":true}))
            .is_err()
    );
    Ok(())
}
