"""Declare a two-grain catalogue without storage handles or credentials."""

from galadril_plugin_sdk.analytics import DashboardTemplate


def template(target: str) -> DashboardTemplate:
    """Bind event references to one local entity dimension."""
    return DashboardTemplate.model_validate(
        {
            "version": 1,
            "title": "Events by entity",
            "sources": [
                {
                    "id": s,
                    "label": s,
                    "grain": grain,
                    "input": {"kind": s, "fields": [alias]},
                }
                for s, grain, alias in (
                    ("instances", "entity", "key"),
                    ("events", "event", "owner"),
                )
            ],
            "fields": [
                {
                    "id": "key",
                    "label": "Key",
                    "source": "instances",
                    "kind": "text",
                },
                {
                    "id": "owner",
                    "label": "Owner",
                    "source": "events",
                    "kind": "relation",
                },
            ],
            "relations": [
                {
                    "id": "link",
                    "from": "owner",
                    "to": target,
                    "cardinality": "manyToOne",
                }
            ],
            "measures": [
                {
                    "id": "total",
                    "label": "Events",
                    "source": "events",
                    "field": "owner",
                    "op": "count",
                }
            ],
            "widgets": [
                {
                    "id": "counts",
                    "title": "Events",
                    "kind": "pivot",
                    "rows": ["key"],
                    "columns": [],
                    "measures": ["total"],
                }
            ],
        }
    )


def main() -> None:
    """Round-trip the wire contract and reject a same-source link."""
    definition = template("key")
    wire = definition.model_dump_json(by_alias=True, exclude_none=True)
    assert DashboardTemplate.model_validate_json(wire) == definition
    try:
        template("owner")
    except ValueError as error:
        assert "Invalid analytics relation" in str(error)
    else:
        raise AssertionError("Same-source link accepted")
    print(wire)


if __name__ == "__main__":
    main()
