//! Time and selector validation happens before tenant evidence is queried.

#[path = "../src/domain/evidence.rs"]
mod evidence;

#[test]
fn evidence_queries_require_a_bounded_period_and_well_formed_filters()
-> anyhow::Result<()> {
    use evidence::EvidenceFilter;
    let filter: EvidenceFilter = serde_json::from_value(
        serde_json::json!({"fromMs":0,"untilMs":1000,"participant":"Person@Example.org"}),
    )?;
    assert_eq!(
        filter.validated()?.fields().participant.as_deref(),
        Some("person@example.org")
    );
    for value in [
        serde_json::json!({"fromMs":1000,"untilMs":0}),
        serde_json::json!({"fromMs":-1,"untilMs":1000}),
        serde_json::json!({"fromMs":0,"untilMs":1000,"originator":"a@example.org\nBcc:x@example.org"}),
        serde_json::json!({"fromMs":0,"untilMs":1000,"ontologyId":" "}),
    ] {
        assert!(
            serde_json::from_value::<EvidenceFilter>(value)?
                .validated()
                .is_err()
        );
    }
    assert!(
        serde_json::from_value::<EvidenceFilter>(
            serde_json::json!({"fromMs":0,"untilMs":1,"tenant":"other"})
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn evidence_projection_retains_event_provenance_and_rank_status()
-> anyhow::Result<()> {
    let mut row: evidence::EvidenceRow = serde_json::from_value(
        serde_json::json!({"sourceId":"mail","eventId":"event","eventTimeMs":1,"unitId":"a".repeat(64),"title":"Subject","text":"Body","metadata":{},"facts":[{"subject":"Alice","predicate":"sent","object":"message"}]}),
    )?;
    row.event_time_us = 1_003;
    let position = evidence::EvidencePosition::try_from(&row)?;
    assert!(position.requires_anchor());
    let internal = evidence::EvidencePosition::scan_past(&row);
    assert!(!internal.requires_anchor());
    assert!(serde_json::to_value(internal).is_err());
    assert_eq!(position.micros, 1_003);
    assert_eq!(position.source, "mail");
    assert_eq!(position.event, "event");
    assert_eq!(position.unit, row.unit_id);
    let mut rewritten = row.clone();
    rewritten.text = "replacement".into();
    assert_ne!(position, evidence::EvidencePosition::try_from(&rewritten)?);
    rewritten = row.clone();
    rewritten.facts.clear();
    assert_ne!(position, evidence::EvidencePosition::try_from(&rewritten)?);
    rewritten = row.clone();
    rewritten.metadata = serde_json::json!({"originator":"changed"});
    assert_ne!(position, evidence::EvidencePosition::try_from(&rewritten)?);
    assert!(serde_json::to_value(&row)?.get("eventTimeUs").is_none());
    let page = evidence::EvidencePage {
        items: vec![row],
        after: None,
        engine: "chronology".into(),
        warnings: vec![],
    };
    assert_eq!(
        serde_json::to_value(page)?.pointer("/items/0/eventId"),
        Some(&serde_json::json!("event"))
    );
    Ok(())
}

#[test]
fn evidence_filter_normalizes_an_owned_selector_in_its_existing_buffer()
-> anyhow::Result<()> {
    let filter: evidence::EvidenceFilter = serde_json::from_value(
        serde_json::json!({"fromMs":0,"untilMs":1000,"participant":"  Person@Example.org  "}),
    )?;
    let original_buffer = filter
        .participant
        .as_ref()
        .ok_or_else(|| anyhow::anyhow!("missing fixture address"))?
        .as_ptr();

    let validated = filter.validated()?;
    let participant = validated
        .fields()
        .participant
        .as_ref()
        .ok_or_else(|| anyhow::anyhow!("missing validated address"))?;
    assert_eq!(participant, "person@example.org");
    assert_eq!(participant.as_ptr(), original_buffer);
    Ok(())
}

#[test]
fn validated_evidence_filter_preserves_the_cursor_scope_encoding()
-> anyhow::Result<()> {
    let normalized = serde_json::json!({
        "fromMs": 0,
        "untilMs": 1000,
        "originator": null,
        "participant": "person@example.org",
        "correlationId": null,
        "documentId": "document-1",
        "ontologyId": null
    });
    let cursor_filter: evidence::EvidenceFilter =
        serde_json::from_value(normalized)?;
    let incoming: evidence::EvidenceFilter =
        serde_json::from_value(serde_json::json!({
            "fromMs": 0,
            "untilMs": 1000,
            "participant": "Person@Example.org",
            "documentId": " document-1 "
        }))?;

    let validated: evidence::ValidatedEvidenceFilter = incoming.validated()?;
    assert_eq!(
        serde_json::to_vec(&validated)?,
        serde_json::to_vec(&cursor_filter)?
    );
    Ok(())
}
