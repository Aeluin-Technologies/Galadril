"""Pure runtime DAG fixture shared by contract and interservice tests."""


def pipeline_fixture(
    tenant_id: str,
    pipeline_id: str,
    *,
    investigation: dict[str, object] | None = None,
    measured: bool = False,
) -> dict[str, object]:
    """Returns one deterministic source-to-sink runtime DAG."""
    return {
        "version": 1,
        "name": pipeline_id,
        "sources": [
            _measured_source(tenant_id)
            if measured
            else _text_source(tenant_id),
            {
                "id": "e2e_empirical",
                "topic": "e2e.raw",
                "match_pattern": (
                    rf"^{tenant_id}/raw/(?:sales/(?:[a-f0-9]{{32}}/)?sales-[0-9]{{2}}|returns/(?:[a-f0-9]{{32}}/)?returns-[0-9]{{2}}|trial/(?:[a-f0-9]{{32}}/)?trial-(?:24|205))\.csv$"
                ),
                "schema_path": "schemas/avro/text.avsc",
                "parser": "csv",
                "source_kind": "e2e_empirical",
            },
        ],
        "pipeline": [
            {
                "step": "infer",
                "type": "inference",
                "input_from": ["e2e_measured" if measured else "e2e_text"],
                "model": "e2e_deterministic",
                "artifact_path": "/tmp/galadril-e2e-model",
                "params": {
                    "action": "embed",
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity",
                },
            },
            {
                "step": "resolve",
                "type": "resolve",
                "input_from": ["infer"],
                "params": {
                    "gol_state_symbol_key": "e2e.lifecycle::IdentityPrototype",
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity",
                    "modality": "e2e",
                    "threshold": 0.85,
                    "entity_type": "E2E_ENTITY",
                },
            },
            {
                "step": "sink",
                "type": "sink",
                "connector": "postgres",
                "input_from": ["resolve"],
                "params": {
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity",
                    "entity_type": "E2E_ENTITY",
                    "modality": "e2e",
                    "state_type": "E2E_OBSERVATION",
                    "gol_symbol_key": "e2e.lifecycle::E2EEntity",
                    "gol_event_symbol_key": "e2e.lifecycle::E2EObservation",
                    "gol_edge_symbol_key": "e2e.lifecycle::ObservationEdge",
                    "gol_entity_state_symbol_key": "e2e.lifecycle::ObservationState",
                    "gol_embedding_symbol_key": "e2e.lifecycle::ObservationEmbedding",
                },
            },
            {
                "step": "causal",
                "type": "causal",
                **(
                    {"ontology_required": True}
                    if investigation is not None
                    else {}
                ),
                "input_from": [],
                "params": {
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EObservation",
                    "gol_state_symbol_key": "e2e.lifecycle::CausalRun",
                    "gol_derived_symbol_key": "e2e.lifecycle::CausalLink",
                    "gol_required_symbols": ["e2e.lifecycle::ObservationState"],
                    "trigger": "on_demand",
                    "amarth_target_outcome": "E2E_OBSERVATION.confidence"
                    if investigation is None
                    else "E2E_OBSERVATION.y",
                    **(
                        {"investigation": investigation}
                        if investigation is not None
                        else {}
                    ),
                    "amarth_window_size": "30m",
                    "lookback": "30m",
                    "bucket": "1s",
                    "max_events": 64,
                    "max_states": 64,
                    "k_min": 0,
                    "k_max": 0,
                    "max_vertices": 8,
                    "include_presence_links": False,
                },
            },
            {
                "step": "empirical_infer",
                "type": "inference",
                "input_from": ["e2e_empirical"],
                "model": "e2e_deterministic",
                "artifact_path": "/tmp/galadril-e2e-model",
                "params": {
                    "action": "embed",
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity",
                },
            },
            {
                "step": "empirical_resolve",
                "type": "resolve",
                "input_from": ["empirical_infer"],
                "params": {
                    "gol_state_symbol_key": "e2e.lifecycle::IdentityPrototype",
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity",
                    "modality": "e2e",
                    "threshold": 0.85,
                    "entity_type": "E2E_ENTITY",
                },
            },
            {
                "step": "empirical_sink",
                "type": "sink",
                "connector": "postgres",
                "input_from": ["empirical_resolve"],
                "params": {
                    "gol_transfer_symbol_key": "e2e.lifecycle::E2EEntity",
                    "entity_type": "E2E_ENTITY",
                    "modality": "e2e",
                    "state_type": "E2E_OBSERVATION",
                    "gol_symbol_key": "e2e.lifecycle::E2EEntity",
                    "gol_event_symbol_key": "e2e.lifecycle::E2EObservation",
                    "gol_edge_symbol_key": "e2e.lifecycle::ObservationEdge",
                    "gol_entity_state_symbol_key": "e2e.lifecycle::ObservationState",
                    "gol_embedding_symbol_key": "e2e.lifecycle::ObservationEmbedding",
                },
            },
        ],
    }


def _text_source(tenant_id: str) -> dict[str, object]:
    return {
        "id": "e2e_text",
        "topic": "e2e.raw",
        "match_pattern": (
            rf"^{tenant_id}/raw/default/(?:[a-f0-9]{{32}}/)?"
            r"(?:e2e-record(?:-[0-9]{2,3})?|e2e-failing-record)\.txt$"
        ),
        "schema_path": "schemas/avro/text.avsc",
        "parser": "text",
        "source_kind": "e2e_fixture",
    }


def _measured_source(tenant_id: str) -> dict[str, object]:
    """Bind the JSON envelope to the fixture's single inference input."""
    return {
        **_text_source(tenant_id),
        "id": "e2e_measured",
        "parser": "json",
        "group_id": "default",
        "match_pattern": (
            rf"^{tenant_id}/raw/default/[a-f0-9]{{32}}/"
            r"e2e-record(?:-(?:[0-2][0-9]|3[0-5]))?\.json$"
        ),
        "content_types": ["application/json"],
        "ingestion_block": "infer",
        "ingestion": {
            "ontology_id": "e2e.lifecycle",
            "symbol_key": "e2e.lifecycle::E2EEntity",
            "max_bytes": 1_048_576,
            "formats": [
                {"media_type": "application/json", "extensions": ["json"]}
            ],
            "destination": "observations",
            "effects": ["store", "read"],
        },
    }


def attachment_source(tenant_id: str, symbol: str) -> dict[str, object]:
    """Bind the primary trigger and independent evidence to the same GOL step."""
    common = {
        "ontology_id": "e2e.lifecycle",
        "symbol_key": f"e2e.lifecycle::{symbol}",
        "max_bytes": 1_048_576,
        "formats": [{"media_type": "text/plain", "extensions": ["txt"]}],
    }
    return {
        **_text_source(tenant_id),
        "group_id": "default",
        "content_types": ["text/plain"],
        "ingestion_block": "infer",
        "ingestion": {
            **common,
            "destination": "observations",
            "effects": ["store", "read"],
        },
        "secondary_ingestion": {
            "match_pattern": (
                rf"^{tenant_id}/raw/default/[a-f0-9]{{32}}/"
                r"(?:active|quiet|sample-(?:north|south)|cycle-(?:first|second)|decision-outcomes|observations)\.txt$"
            ),
            "contract": {
                **common,
                "destination": "evidence",
                "effects": ["attach"],
            },
        },
    }
