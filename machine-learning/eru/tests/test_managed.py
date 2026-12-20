"""One bounded extraction, with no executable model choice or local weights."""

import json

import pytest
from eru.common.managed import extraction_request, extraction_response

_TEXT = "Alice visited Paris."
_GRAPH = {
    "entities": [
        {"id": "e1", "text": "Alice", "type": "PERSON"},
        {"id": "e2", "text": "Paris", "type": "PLACE"},
    ],
    "relations": [
        {"source_id": "e1", "target_id": "e2", "relation_type": "visited"}
    ],
}


def test_managed_eru_uses_one_schema_and_returns_only_grounded_nodes() -> None:
    request = extraction_request(_TEXT)
    assert set(request) == {"prompt", "schema", "max_tokens"}
    assert _TEXT in str(request["prompt"])
    assert "entities" in str(request["schema"])
    assert extraction_response(_TEXT, json.dumps(_GRAPH).encode()) == _GRAPH
    assert extraction_response(_TEXT, b'{"entities":[],"relations":[]}') == {
        "entities": [],
        "relations": [],
    }
    for text in ("", " ", "a" * 16_385):
        with pytest.raises(ValueError):
            extraction_request(text)


def test_managed_eru_rejects_untrusted_graphs_and_receipt_fields() -> None:
    entity = {"id": "e1", "text": "Alice", "type": "PERSON"}
    relation = {
        "source_id": "e1",
        "target_id": "e2",
        "relation_type": "visited",
    }
    for graph in (
        _GRAPH | {"execution": {"provider": "untrusted"}},
        _GRAPH | {"entities": [entity, entity]},
        _GRAPH | {"relations": [relation, relation]},
        _GRAPH | {"relations": [relation | {"target_id": "missing"}]},
        {"entities": [entity | {"text": "invented"}], "relations": []},
        {"entities": [entity | {"provider": "other"}], "relations": []},
        {"entities": [entity] * 257, "relations": []},
    ):
        with pytest.raises(ValueError):
            extraction_response(_TEXT, json.dumps(graph).encode())
    with pytest.raises(ValueError):
        extraction_response(_TEXT, b" " * 1_048_577)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
