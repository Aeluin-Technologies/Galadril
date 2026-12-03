"""Check the Eru adapter's relation request contract without loading models."""

import pytest
from galadril_inference.common.exceptions import SchemaValidationError
from galadril_inference.models.text.eru import parse_relation_config


def test_relation_configuration_preserves_explicit_and_default_endpoints() -> (
    None
):
    definitions, constraints = parse_relation_config(
        [
            {
                "name": "employed_by",
                "description": "Identifies the employer.",
                "allowed_targets": ["ORGANIZATION"],
            }
        ],
        ["PERSON", "ORGANIZATION"],
        ["CONCEPT"],
    )

    [definition] = definitions
    [constraint] = constraints
    assert definition.name == constraint.relation == "employed_by"
    assert constraint.allowed_source == {"PERSON", "ORGANIZATION", "CONCEPT"}
    assert constraint.allowed_target == {"ORGANIZATION"}


def test_relation_configuration_rejects_coerced_relation_names() -> None:

    with pytest.raises(SchemaValidationError):
        parse_relation_config(
            [{"name": 42, "description": "An invalid relation."}], [], []
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
