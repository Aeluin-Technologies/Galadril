use super::*;

#[test]
fn parse_global_query_extracts_tokens_conservatively() {
    let p = parse_global_query(
        "entity_id:e1 event:trigger modality:vision hello world",
    );
    assert_eq!(p.entity_id, Some("e1"));
    assert_eq!(p.event_type, Some("trigger"));
    assert_eq!(p.modality, Some("vision"));
    assert_eq!(p.free_text, "hello world");
}

#[test]
fn parse_global_query_plain_text() {
    let p = parse_global_query("hello");
    assert_eq!(p.free_text, "hello");
    assert_eq!(p.entity_id, None);
}

#[test]
fn structured_search_requires_a_retrieval_constraint() {
    assert!(StructuredSearchQuery::default().normalized().is_err());
    assert!(
        StructuredSearchQuery {
            modality: Some("vision"),
            ..StructuredSearchQuery::default()
        }
        .normalized()
        .is_err()
    );
    let query = StructuredSearchQuery {
        entity_id: Some(" entity-1 "),
        ..StructuredSearchQuery::default()
    }
    .normalized();
    assert!(matches!(
        query,
        Ok(StructuredSearchQuery {
            entity_id: Some("entity-1"),
            ..
        })
    ));
}

#[test]
fn token_only_global_query_does_not_embed_filter_syntax() {
    let parsed = parse_global_query("event:trigger modality:vision");
    assert_eq!(parsed.free_text, "");
    assert_eq!(parsed.event_type, Some("trigger"));
    assert_eq!(parsed.modality, Some("vision"));
}

#[test]
fn parse_global_query_removes_filters_after_free_text() {
    let p = parse_global_query(
        "hello world entity_id:e1 event:trigger modality:vision",
    );
    assert_eq!(p.entity_id, Some("e1"));
    assert_eq!(p.event_type, Some("trigger"));
    assert_eq!(p.modality, Some("vision"));
    assert_eq!(p.free_text, "hello world");
}
