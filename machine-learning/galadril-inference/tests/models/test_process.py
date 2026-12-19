"""Behavioral and metamorphic tests for qualified process evidence."""

from itertools import product
from pathlib import Path

import pytest
from galadril_inference.models.process import ObjectCentricProcess
from galadril_inference.models.process_events import Event
from galadril_inference.models.process_traces import Budget, reconstruct
from galadril_inference.partition.contracts import Plan, Report, Snapshot
from galadril_inference.partition.execution import Memo, execute


def scan(rows: list[dict[str, object]], **options: object) -> Report:
    features = ["event", "activity", "objects", "end_ms"]
    if isinstance(optional := options.get("optional"), str):
        features.extend(optional.split(","))
    plan = Plan.model_validate(
        {
            "features": features,
            "version": "1.0.0",
            "axes": [{"field": "group", "kind": "category"}],
            "discovery": {"series": "cases", "parameters": options},
        }
    )
    return execute(ObjectCentricProcess(), plan, Snapshot.model_validate(rows))


def event(
    i: int, activity: str, start: int, end: int, *objects: str
) -> dict[str, object]:
    return dict(
        event=str(i),
        activity=activity,
        objects=list(objects),
        start_ms=start,
        end_ms=end,
        ready_ms=start - 1,
        resource="R",
        group="G",
        cost_minor=5,
    )


def test_partial_order_and_event_grain() -> None:
    rows = [
        event(1, "A", 1, 3, "x", "y"),
        event(2, "B", 3, 6, "x"),
        event(3, "C", 4, 7, "x"),
        event(4, "A", 8, 10, "x", "y"),
    ]
    params: dict[str, object] = dict(
        optional="start_ms,ready_ms,resource,cost_minor",
        currency="EUR",
        capacity=2,
        window_start_ms=0,
        window_end_ms=12,
        no_rework=True,
        expected="A>B,A>C,B>A,C>A,A>A",
    )
    report = scan(rows, **params)
    assert report.discovery and report.discovery.findings[0].active
    tables = report.tables
    assert tables and tables == scan(rows[::-1], **params).tables
    summary = tables["summary"][0]
    assert summary["events"] == 4 and summary["objects"] == 2
    assert summary["processing_ms"] == 10 and summary["waiting_ms"] == 4
    assert summary["cost_minor"] == 20
    assert summary["repeats"] == 2
    assert {(e["source"], e["target"]) for e in tables["edges"]} == {
        ("A", "B"),
        ("A", "C"),
        ("B", "A"),
        ("C", "A"),
        ("A", "A"),
    }
    assert len(tables["parallel"]) == 1
    r = tables["resources"][0]
    assert r["peak_active"] == 2 and r["busy_ms"] == 8 and r["queue_peak"] == 1
    assert r["utilization"] == 10 / 24
    assert Report.model_validate_json(report.model_dump_json()) == report


def test_incomparable_points_do_not_prove_parallelism() -> None:
    rows = [
        event(1, "A", 2, 2, "x"),
        event(2, "A", 2, 2, "x"),
        event(3, "B", 3, 3, "x"),
    ]
    tables = scan(rows).tables
    assert tables and "parallel" not in tables
    assert tables["summary"][0]["repeats"] == 0
    assert tables["summary"][0]["ambiguous_pairs"] == 1
    assert "processing_ms" not in tables["summary"][0]
    assert "gap_ms" not in tables["edges"][0]
    assert "duration_ms" not in tables["variants"][0]
    assert tables["edges"][0]["count"] == 2


def test_equal_layers_with_different_predecessors_are_distinct_variants() -> (
    None
):
    rows = [
        event(1, "A", 1, 2, "x"),
        event(2, "B", 1, 4, "x"),
        event(3, "C", 3, 6, "x"),
        event(4, "A", 1, 2, "y"),
        event(5, "B", 1, 3, "y"),
        event(6, "C", 3, 6, "y"),
    ]
    tables = scan(rows, optional="start_ms").tables
    assert tables and len(tables["variants"]) == 2
    assert len({r["variant"] for r in tables["variants"]}) == 2


def test_observations_and_hypotheses_do_not_claim_causes() -> None:
    rows = [event(1, "A", 2, 5, "x"), event(2, "B", 5, 9, "x")]
    rows[0].update(state="open")
    rows[1].update(state="closed")
    tables = scan(
        rows,
        optional="start_ms,ready_ms,resource,state",
        required="C",
        expected="A>C",
        wait_limit_ms=0,
        capacity=1,
        window_start_ms=0,
        window_end_ms=10,
        utilization_limit=0.8,
        horizon_ms=2,
    ).tables
    assert tables
    assert tables["summary"][0]["violations"] == 2
    assert (
        tables["states"][0]["source"] == "open"
        and tables["states"][0]["target"] == "closed"
    )
    assert tables["summary"][0]["throughput_per_hour"] == 720000
    assert {row["status"] for row in tables["diagnostics"]} == {
        "candidate",
        "observed",
        "estimate",
    }


def test_invalid_inputs_fail_closed() -> None:
    row = event(1, "A", 1, 2, "x")
    with pytest.raises(ValueError):
        scan([row, row])
    for key, value in (
        ("ready_ms", 2),
        ("end_ms", False),
        ("objects", ["x", "x"]),
        ("start_ms", 3),
    ):
        with pytest.raises(ValueError):
            scan([{**row, key: value}], optional="start_ms,ready_ms")
    with pytest.raises(ValueError):
        scan([row], optional="cost_minor")
    with pytest.raises(ValueError):
        scan([row], capacity=1)
    report = scan([row]).model_dump()
    for invalid in (2**53, -(2**53), 18_014_398_509_481_984.0):
        with pytest.raises(ValueError):
            Report.model_validate(
                {**report, "tables": {"activity": [{"count": invalid}]}}
            )


def test_changed_object_partition_invalidates_only_its_own_evidence() -> None:
    model = ObjectCentricProcess()
    plan = Plan.model_validate(
        {
            "features": ["event", "activity", "objects", "end_ms"],
            "version": "1.0.0",
            "axes": [{"field": "group", "kind": "category"}],
            "discovery": {"series": "cases", "parameters": {"no_rework": True}},
        }
    )
    rows = [
        event(1, "A", 1, 2, "x"),
        event(2, "A", 2, 3, "x"),
        dict(event(3, "B", 1, 2, "y"), group="H"),
    ]
    memo = Memo()
    initial = execute(
        model, plan, Snapshot.model_validate(rows), memo=memo, scope="one"
    )
    assert len(initial.nodes) == 3
    assert memo.hits == 0
    rows[0]["activity"] = "C"
    snapshot = Snapshot.model_validate(rows)
    changed = execute(model, plan, snapshot, memo=memo, scope="one")
    assert memo.hits == 1 and changed.tables != initial.tables
    assert changed == execute(model, plan, snapshot, memo=memo, scope="one")
    assert memo.hits == 3
    assert changed == execute(model, plan, snapshot, memo=memo, scope="two")
    assert memo.hits == 0
    committed = dict(memo.entries)
    with pytest.raises(ValueError):
        execute(
            model,
            plan,
            Snapshot.model_validate([*rows, rows[0]]),
            memo=memo,
            scope="two",
        )
    assert memo.entries == committed

    limited = execute(
        model, plan, snapshot, memo=memo, scope="two", node_bytes=2500
    )
    assert limited.discovery and limited.discovery.truncated
    assert len(limited.nodes) == 1
    assert memo.hits == len(memo.entries) == 1


def test_interval_orders_against_exhaustive_transitive_reduction() -> None:
    """Compare every triple of six intervals with a cubic precedence oracle."""
    intervals = [(a, b) for a in range(3) for b in range(a, 3)]

    def earlier(a: Event, b: Event) -> bool:
        return a.start < b.start and a.end <= b.start

    signatures: dict[str, set[tuple[str, str]]] = {}
    for schedule in product(intervals, repeat=3):
        events = [
            Event(str(i), str(i), ("x",), end, start, start, None, 0, None)
            for i, (start, end) in enumerate(schedule)
        ]
        trace = reconstruct(events, Budget())
        direct = {
            (a.key, b.key)
            for a in events
            for b in events
            if earlier(a, b)
            and not any(earlier(a, c) and earlier(c, b) for c in events)
        }
        assert {
            (a.key, step.event.key)
            for step in trace.steps
            for a in step.follows
        } == direct
        assert signatures.setdefault(trace.variant, direct) == direct
        overlap = {
            frozenset((a.key, b.key))
            for a in events
            for b in events
            if a != b and max(a.start, b.start) < min(a.end, b.end)
        }
        assert {
            frozenset((a.key, step.event.key))
            for step in trace.steps
            for a in step.concurrent
        } == overlap
        assert reconstruct(events[::-1], Budget()) == trace


def test_all_or_nothing_work_and_table_bounds() -> None:
    with pytest.raises(ValueError, match="relation budget"):
        scan(
            [event(i, "A", 1, 3, "x") for i in range(800)], optional="start_ms"
        )
    with pytest.raises(ValueError, match="Too many variants"):
        scan([event(i, str(i), 1, 3, str(i)) for i in range(513)])


def test_membership_evidence_preserves_types_readiness_and_states() -> None:
    rows = [event(1, "A", 5, 6, "y", "x"), event(2, "B", 9, 10, "x", "y")]
    rows[0].update(
        state=["open", "paid"],
        object_types=["case", "invoice"],
        qualifiers=["input", "payment"],
        object_ready_ms=["1", "3"],
    )
    rows[1].update(
        state=["posted", "closed"],
        object_types=["invoice", "case"],
        qualifiers=["payment", "output"],
        object_ready_ms=["7", "8"],
    )
    options = "start_ms,object_types,qualifiers,object_ready_ms,state"
    tables = scan(rows, optional=options).tables
    assert tables
    assert tables["summary"][0]["synchronization_ms"] == 3
    assert "waiting_ms" not in tables["summary"][0]
    assert len(tables["bindings"]) == 4
    assert {(e["source"], e["target"]) for e in tables["states"]} == {
        ("paid", "posted"),
        ("open", "closed"),
    }
    for bad in (
        {"object_ready_ms": ["10", "8"]},
        {"state": ["closed"]},
        {"object_types": ["case", "invoice"]},
        {"qualifiers": [""]},
    ):
        with pytest.raises(ValueError):
            scan([rows[0], {**rows[1], **bad}], optional=options)


def test_capacity_witness_and_duration_concentration() -> None:
    rows = [
        event(1, "A", 1, 2, "first"),
        event(2, "A", 2, 3, "second"),
        dict(event(3, "B", 3, 9, "third"), group="H"),
        dict(event(4, "B", 4, 10, "fourth"), group="H"),
    ]
    report = scan(
        rows,
        optional="start_ms,resource",
        capacity=1,
        window_start_ms=0,
        window_end_ms=12,
    )
    assert report.tables and len(report.nodes) == 3
    diagnostics = {row["kind"]: row for row in report.tables["diagnostics"]}
    assert diagnostics["capacity_conflict"]["example"] == "4"
    assert diagnostics["capacity_conflict"]["status"] == "observed"
    assert diagnostics["capacity_pressure"]["status"] == "candidate"
    assert report.tables["resources"][0]["busy_ms"] == 9
    assert report.tables["resources"][0]["utilization"] == 14 / 12
    assert report.discovery
    assert {
        item.evidence["processing_ms"] for item in report.discovery.findings
    } == {2, 12, 14}


@pytest.mark.parametrize(
    "options",
    [
        dict(optional="state,state"),
        dict(optional="ready_ms"),
        dict(optional="start_ms", window_start_ms=1, window_end_ms=1),
        dict(optional="start_ms", window_start_ms=1, window_end_ms=2),
        dict(
            optional="start_ms,resource",
            capacity=1,
            window_start_ms=0,
            window_end_ms=3,
            horizon_ms=4,
        ),
        dict(utilization_limit=0.8),
        dict(wait_limit_ms=1),
        dict(no_rework="true"),
        dict(unsupported=True),
    ],
)
def test_require_evidence_for_measurements(options: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        scan([event(1, "A", 1, 2, "x")], **options)


def test_validate_membership_ticks_and_cost() -> None:
    row = event(1, "A", 1, 2, "x", "y")
    for value in ("01", "-0", "0.1", "9007199254740992"):
        with pytest.raises(ValueError):
            scan(
                [dict(row, object_ready_ms=[value, "0"])],
                optional="start_ms,object_ready_ms",
            )
    with pytest.raises(ValueError):
        scan([dict(row, cost_minor=-1)], optional="cost_minor", currency="EUR")
    with pytest.raises(ValueError):
        scan([dict(row, state="shared")], optional="state")


def test_check_method_identity(tmp_path: Path) -> None:
    model = ObjectCentricProcess()
    model.download(str(tmp_path))
    model.load(str(tmp_path))
    (tmp_path / "algorithm").write_text("different", encoding="utf-8")
    with pytest.raises(ValueError, match="artifact"):
        model.load(str(tmp_path))
    model.cleanup()


def test_complete_components_only_with_explicit_admission_limits() -> None:
    model = ObjectCentricProcess()
    plan = Plan.model_validate(
        {
            "features": ["event", "activity", "objects", "end_ms"],
            "version": "1.0.0",
            "axes": [{"field": "group", "kind": "category"}],
            "discovery": {"series": "cases"},
        }
    )
    first = Snapshot.model_validate(
        [event(1, "A", 1, 2, "x", "y"), event(2, "B", 3, 4, "y")]
    )
    second = Snapshot.model_validate([event(3, "B", 1, 2, "z")])
    parts = (first, second)
    (combined,) = model.batches(plan, parts, rows=3)
    assert combined.root == first.root + second.root
    assert tuple(model.batches(plan, parts, rows=2)) == parts
    assert (
        tuple(
            model.batches(
                plan, parts, bytes_limit=len(first.model_dump_json().encode())
            )
        )
        == parts
    )
    for conflict in (event(3, "A", 4, 5, "x"), event(2, "A", 4, 5, "z")):
        with pytest.raises(ValueError, match="independent"):
            tuple(
                model.batches(
                    plan, (first, Snapshot.model_validate([conflict])), rows=2
                )
            )
    with pytest.raises(ValueError, match="component"):
        tuple(model.batches(plan, parts, rows=1))
    with pytest.raises(ValueError, match="component"):
        tuple(model.batches(plan, parts, bytes_limit=32))
    with pytest.raises(ValueError, match="population"):
        tuple(model.batches(plan, ()))


def test_local_tables_require_a_complete_evaluated_slice() -> None:
    rows = [
        event(1, "A", 1, 2, "x"),
        event(2, "B", 2, 4, "x"),
        dict(event(3, "C", 1, 2, "z"), group="H"),
    ]
    report = scan(rows, detail_depth=1)
    assert report.tables
    root, *children = report.nodes
    assert root.tables is None and len(children) == 2
    for node in children:
        assert node.tables
        assert node.tables["summary"][0]["events"] == node.size
        assert {row["activity"] for row in node.tables["activities"]} == (
            {"A", "B"} if node.size == 2 else {"C"}
        )
    assert all(n.tables is None for n in scan(rows).nodes)
    payload = report.model_dump()
    with pytest.raises(ValueError):
        Report.model_validate({**payload, "discovery": None, "tables": None})
    with pytest.raises(ValueError):
        Report.model_validate(
            {
                **payload,
                "nodes": [
                    dict(root.model_dump(), tables=report.tables),
                    *children,
                ],
            }
        )
    with pytest.raises(ValueError):
        scan(rows, detail_depth=13)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-s"]))
