"""Show how a shared event affects two traces without duplicating cost."""

from galadril_inference.models.process import ObjectCentricProcess
from galadril_inference.partition import Plan, Snapshot, execute


def main() -> None:
    """Compare object-level transitions against event-level totals."""
    plan = Plan.model_validate(
        {
            "features": [
                "event",
                "activity",
                "objects",
                "end_ms",
                "start_ms",
                "cost_minor",
            ],
            "version": "1.0.0",
            "axes": [{"field": "batch", "kind": "category"}],
            "discovery": {
                "series": "traces",
                "parameters": {
                    "optional": "start_ms,cost_minor",
                    "currency": "EUR",
                },
            },
        }
    )
    events = [
        {
            "event": str(i),
            "activity": activity,
            "objects": objects,
            "start_ms": 2 * i,
            "end_ms": 2 * i + 1,
            "batch": "first",
            "cost_minor": 10,
        }
        for i, (activity, objects) in enumerate(
            (("open", ["a", "b"]), ("review", ["a"]), ("close", ["a", "b"]))
        )
    ]
    model = ObjectCentricProcess()
    tables = execute(model, plan, Snapshot.model_validate(events)).tables
    assert (
        tables
        and tables
        == execute(model, plan, Snapshot.model_validate(events[::-1])).tables
    )
    summary = tables["summary"][0]
    assert (summary["events"], summary["objects"], summary["cost_minor"]) == (
        3,
        2,
        30,
    )
    assert {(edge["source"], edge["target"]) for edge in tables["edges"]} == {
        ("open", "review"),
        ("review", "close"),
        ("open", "close"),
    }
    print(summary)


if __name__ == "__main__":
    main()
