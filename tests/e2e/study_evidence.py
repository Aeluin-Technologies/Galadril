"""Verify the signed CausalRun against the authenticated analytical projection."""

from __future__ import annotations

import json

import pytest
from assertions import require_json_object, require_mapping, require_sequence
from clients import GraphQLOperationError
from gateway_scenario import GatewayScenario

#: Request a full analytical snapshot or its delta against a known snapshot.
STUDY_QUERY = """
    query Study($definition: String!, $known: String) {
        analyticalSnapshot(definition: $definition, known: $known)
    }
"""
_COLUMNS = {
    "graph": "text",
    "kind": "text",
    "status": "text",
    "method": "text",
    "detail": "text",
    "run": "text",
    "samples": "integer",
    "value": "decimal",
    "lower": "decimal",
    "upper": "decimal",
}


def study_definition(entity: str, run: str) -> str:
    """Pin all analytical fields to one entity and one signed run key."""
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


def _check_proposals(parsed: dict[str, object]) -> None:
    """Reconcile the signed native proposals without loading Amarth in the client."""
    plan = require_mapping(parsed["plan"], "study design")
    graphs = [
        require_mapping(g, "hypothesis")
        for g in require_sequence(plan["graphs"], "graphs")
    ]
    dossier = require_mapping(parsed["dossier"], "study dossier")
    assert dossier["version"] == 1
    assert dossier["identity"] == "unassessed"
    assert dossier["next_step"] == "review_proposals"
    assert dossier["predecessor"] is None
    for key in ("source", "commitment", "question"):
        digest = dossier[key]
        assert isinstance(digest, str) and len(digest) == 64
        assert len(bytes.fromhex(digest)) == 32
    records = require_sequence(parsed["records"], "evidence")
    claimed: set[int] = set()

    def claim(offset: object, graph: object) -> dict[str, object]:
        assert type(offset) is int and 0 <= offset < len(records)
        assert offset not in claimed
        claimed.add(offset)
        record = require_mapping(records[offset], "signed evidence")
        assert record["graph"] == graph and record["scale"] == 1
        return record

    for offset in require_sequence(dossier["context"], "search"):
        claim(offset, "")
    proposals = require_sequence(dossier["proposals"], "proposals")
    _, raw_provider = require_sequence(parsed["methods"], "providers")
    provider = require_mapping(raw_provider, "structural provider")
    assert provider["identification"] == "dowhy.backdoor"
    assert (provider["name"], provider["version"]) == (
        ("amarth.conditional", "6")
        if plan.get("modifier")
        else ("amarth.additive", "2")
    )
    for graph, raw in zip(graphs, proposals, strict=True):
        proposal = require_mapping(raw, "proposal")
        name = graph["name"]
        assert proposal["graph"] == name
        assert proposal["structure"] == "assumed"
        assert proposal["rivals"] == [
            g["name"] for g in graphs if g["name"] != name
        ]
        cohort = require_mapping(proposal["cohort"], "cohort")
        assert cohort["samples"] == (160 if name == "interaction" else 30)
        for offset in require_sequence(proposal["declarations"], "hypotheses"):
            assert claim(offset, name)["kind"] == "hypothesis"
        (raw_verdict,) = require_sequence(proposal["verdicts"], "verdicts")
        verdict = require_mapping(raw_verdict, "method verdict")
        assert verdict["method"] == provider["name"]
        assert verdict["formal"] == verdict["refutation"] == "unassessed"
        refused = name in ("hidden", "shared")
        assert verdict["identification"] == (
            "abstained" if refused else "identified"
        )
        assert verdict["estimation"] == (
            "unassessed" if refused else "estimated"
        )
        decisions: list[object] = []
        for offset in require_sequence(verdict["records"], "provider evidence"):
            row = claim(offset, name)
            assert row["method"] == verdict["method"]
            if row["kind"] == "identification":
                assert row["status"] == verdict["identification"]
                decisions.append(row["detail"])
            if refused:
                assert row["status"] == "abstained"
                assert row["value"] is None
        # Z is the common cause in one study and only the moderator in the
        # randomized panel. The conditional receipt must include it either way.
        if name == "hidden":
            assert decisions == ["missing_assumptions"]
        elif name == "shared":
            assert decisions == ["latent_backdoor_not_excluded"]
            assert proposal["next_step"] == "investigate_shared_causes"
        else:
            assert decisions == ["dowhy_backdoor:[z]"]
    assert claimed == set(range(len(records)))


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
    _check_proposals(parsed)
    records = require_sequence(parsed["records"], "signed records")
    definition = study_definition(entity, run)
    response = await scenario.gateway.execute(
        scenario.uploader_token, STUDY_QUERY, {"definition": definition}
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
        for field in ("graph", "kind", "status", "method", "detail"):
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
            STUDY_QUERY,
            {
                "definition": definition,
                "known": json.dumps({"study": study["snapshot"]}),
            },
        )
    denied.value.require_forbidden(("analyticalSnapshot",))
    return rows
