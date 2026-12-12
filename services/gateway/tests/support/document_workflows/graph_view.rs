use super::workflow_tests::{graph_hit, graph_link};
use super::*;

#[test]
fn graph_view_appends_linked_passages_once_in_expansion_order() -> Result<()> {
    let mut hits = vec![graph_hit("seed")];
    let seed = graph_link("seed", "entity-a", "event-a");
    let entity_match = graph_link("entity-match", "entity-a", "event-b");
    let event_match = graph_link("event-match", "entity-b", "event-a");
    let unrelated = graph_link("unrelated", "entity-b", "event-b");

    let view = extend_graph_view(
        &mut hits,
        vec![seed.clone()],
        vec![
            graph_hit("event-match"),
            graph_hit("seed"),
            graph_hit("unrelated"),
            graph_hit("entity-match"),
            graph_hit("entity-match"),
        ],
        vec![
            unrelated,
            entity_match.clone(),
            event_match,
            seed,
            entity_match,
        ],
    )?;

    let ids = hits
        .iter()
        .map(|hit| hit.unit_id.as_str())
        .collect::<Vec<_>>();
    assert_eq!(ids, ["seed", "event-match", "entity-match"]);
    let links = view
        .iter()
        .map(|link| link.passage_id.as_str())
        .collect::<Vec<_>>();
    assert_eq!(links, ["seed", "entity-match", "event-match"]);
    Ok(())
}

#[test]
fn graph_view_rejects_candidate_overflow_without_adding_passages() {
    let mut hits = vec![graph_hit("seed"); 256];
    let result = extend_graph_view(
        &mut hits,
        vec![graph_link("seed", "entity-a", "event-a")],
        vec![graph_hit("expanded")],
        vec![graph_link("expanded", "entity-a", "event-b")],
    );

    assert!(result.is_err());
    assert_eq!(hits.len(), 256);
    assert!(hits.iter().all(|hit| hit.unit_id == "seed"));
}

#[test]
fn graph_invalidation_keeps_only_first_stage_passages() {
    let mut hits = vec![graph_hit("seed"), graph_hit("expanded")];
    let mut graph = SearchGraph {
        profile: None,
        first_stage_count: 1,
        links: vec![graph_link("seed", "entity-a", "event-a")],
    };

    graph.invalidate(&mut hits);

    assert!(graph.links.is_empty());
    let ids = hits
        .iter()
        .map(|hit| hit.unit_id.as_str())
        .collect::<Vec<_>>();
    assert_eq!(ids, ["seed"]);
}
