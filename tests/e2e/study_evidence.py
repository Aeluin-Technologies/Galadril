"""Verify the signed CausalRun against the authenticated analytical projection."""

from __future__ import annotations

import json

import pytest
from assertions import require_json_object, require_mapping, require_sequence
from clients import GraphQLOperationError
from gateway_scenario import GatewayScenario

_QUERY = """
    query Study($definition: String!, $known: String) {
        analyticalSnapshot(definition: $definition, known: $known)
    }
"""
_COLUMNS = {
    "graph": "text",
    "kind": "text",
    "status": "text",
    "run": "text",
    "samples": "integer",
    "value": "decimal",
    "lower": "decimal",
    "upper": "decimal",
}


def _definition(entity: str, run: str) -> str:
    return json.dumps(
        {
            "version": 1,
            "title": "Causal evidence",
            "sources": [
                {
                    "id": "study",
                    "label": "Study",
                    "grain": "record",
                    "input": {
                        "kind": "causal",
                        "ids": [entity],
                        "run": run,
                        "fields": [
                            f"{name}=@study.{name}" for name in _COLUMNS
                        ],
                    },
                }
            ],
            "fields": [
                {"id": name, "source": "study", "label": name, "kind": kind}
                for name, kind in _COLUMNS.items()
            ],
            "measures": [
                {
                    "id": "support",
                    "source": "study",
                    "field": "samples",
                    "op": "max",
                    "label": "Samples",
                    "role": "causal",
                }
            ],
            "widgets": [
                {
                    "id": "evidence",
                    "title": "Evidence",
                    "kind": "pivot",
                    "rows": ["graph", "kind"],
                    "columns": [],
                    "measures": ["support"],
                }
            ],
        }
    )


async def project_study(
    scenario: GatewayScenario, entity: str, signed: dict[str, object]
) -> list[dict[str, object]]:
    """Compare every record and check denial before snapshot reuse."""
    run = signed["cache_key"]
    assert isinstance(run, str) and len(run) == 64
    report = signed["investigation"]
    assert isinstance(report, str)
    parsed = require_json_object(report, "signed investigation")
    assert parsed["version"] == 1
    records = require_sequence(parsed["records"], "signed records")
    definition = _definition(entity, run)
    response = await scenario.gateway.execute(
        scenario.uploader_token, _QUERY, {"definition": definition}
    )
    payload = response["analyticalSnapshot"]
    assert isinstance(payload, str)
    sources = require_mapping(
        require_json_object(payload, "snapshot")["sources"], "sources"
    )
    study = require_mapping(sources["study"], "study")
    rows = [
        require_mapping(row, "row")
        for row in require_sequence(study["rows"], "rows")
    ]
    assert study["ids"] == [entity] * len(records)
    for row, raw in zip(rows, records, strict=True):
        expected = require_mapping(raw, "signed record")
        assert row["run"] == run
        for field in ("graph", "kind", "status"):
            assert row[field] == expected[field]
        assert row["samples"] == str(expected["samples"])
        for field in ("value", "lower", "upper"):
            if expected.get(field) is None:
                assert row[field] is None
            else:
                assert float(str(row[field])) == pytest.approx(
                    float(str(expected[field]))
                )
    with pytest.raises(GraphQLOperationError) as denied:
        await scenario.gateway.execute(
            scenario.outsider_token,
            _QUERY,
            {
                "definition": definition,
                "known": json.dumps({"study": study["snapshot"]}),
            },
        )
    denied.value.require_forbidden(("analyticalSnapshot",))
    return rows
