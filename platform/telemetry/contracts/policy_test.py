"""Checks invariants that the semantic convention schema cannot express."""

import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

_decode_yaml: Callable[[str], object] = yaml.safe_load


class ErrorContract(BaseModel):
    """Defines the published cross-transport projection of an error code."""

    model_config = ConfigDict(extra="forbid", strict=True)

    meaning: str
    category: str
    retry: str
    http: int
    graphql: str
    grpc: str
    confidentiality: Literal["protected_context", "code_only"]


class EnumMember(BaseModel):
    """Identifies a declared semantic-convention enum member."""

    id: str
    value: str | None = None


class EnumDefinition(BaseModel):
    """Carries the finite set of values available as metric dimensions."""

    members: list[EnumMember]


class AttributeDefinition(BaseModel):
    """Projects authored attribute metadata used by the policy assertions."""

    id: str
    type: str | EnumDefinition
    annotations: dict[str, str] = Field(default_factory=dict)


class AttributeReference(BaseModel):
    """References an attribute declaration by its canonical identifier."""

    ref: str
    requirement_level: str | dict[str, str] | None = None


class AttributeGroup(BaseModel):
    """Collects declarations and references in a semantic attribute group."""

    type: Literal["attribute_group"]
    attributes: list[AttributeDefinition | AttributeReference] = Field(
        default_factory=list
    )


class SpanGroup(BaseModel):
    """Carries the declared span identifier and optional name override."""

    type: Literal["span"]
    id: str
    name: str | None = None


class MetricGroup(BaseModel):
    """Identifies the referenced dimensions of a metric."""

    type: Literal["metric"]
    metric_name: str
    instrument: str
    unit: str
    attributes: list[AttributeReference]


class EventGroup(BaseModel):
    """Distinguishes events, whose payloads can use unbounded attributes."""

    type: Literal["event"]


type Group = Annotated[
    AttributeGroup | SpanGroup | MetricGroup | EventGroup,
    Field(discriminator="type"),
]


class RegistryDocument(BaseModel):
    """Reads the manifest or authored groups needed for policy verification."""

    file_format: str
    schema_url: str | None = None
    groups: list[Group] = Field(default_factory=list)


class ContractPolicyTest(unittest.TestCase):
    """Verifies compatibility, signal identity and metric cardinality."""

    catalog: dict[str, ErrorContract]
    baseline: dict[str, ErrorContract]
    documents: list[RegistryDocument]

    @classmethod
    def setUpClass(cls) -> None:
        catalog, baseline, registry = (Path(arg) for arg in sys.argv[1:])
        error_contracts = TypeAdapter(dict[str, ErrorContract])
        cls.catalog = error_contracts.validate_json(catalog.read_bytes())
        cls.baseline = error_contracts.validate_json(baseline.read_bytes())

        cls.documents = [
            RegistryDocument.model_validate(
                _decode_yaml(model.read_text(encoding="utf-8")), strict=True
            )
            for model in sorted(registry.glob("*.yaml"))
        ]

    def setUp(self) -> None:
        self.groups = [
            group for document in self.documents for group in document.groups
        ]
        self.attributes = {
            attribute.id: attribute
            for group in self.groups
            if isinstance(group, AttributeGroup)
            for attribute in group.attributes
            if isinstance(attribute, AttributeDefinition)
        }

    def test_authored_models_use_a_stable_definition_format(self) -> None:
        for document in self.documents:
            if "schema_url" not in document.model_fields_set:
                self.assertEqual(document.file_format, "definition/1")

    def test_published_error_codes_and_meanings_are_preserved(self) -> None:
        for code, contract in self.baseline.items():
            self.assertEqual(contract, self.catalog.get(code), code)

    def test_codes_are_unique_and_safe_for_each_transport(self) -> None:
        enum = self.attributes["galadril.error.code"].type
        assert isinstance(enum, EnumDefinition)
        member_ids = {member.id for member in enum.members}

        self.assertEqual(len(enum.members), len(member_ids))
        self.assertEqual(member_ids, self.catalog.keys())
        for code, contract in self.catalog.items():
            self.assertRegex(code, r"^[a-z][a-z0-9_]*$")
            self.assertIn(contract.http, range(400, 600))
            self.assertEqual(contract.graphql, code)
            self.assertRegex(contract.grpc, r"^[A-Z_]+$")
            self.assertTrue(contract.category)
            self.assertTrue(contract.meaning)

    def test_business_span_names_are_static(self) -> None:
        for span in (
            group for group in self.groups if isinstance(group, SpanGroup)
        ):
            self.assertRegex(
                span.id, r"^span\.galadril\.[a-z_]+\.[a-z_]+(?:\.[a-z_]+)?$"
            )
            self.assertNotIn("name", span.model_fields_set)

    def test_metrics_accept_only_bounded_operational_values(self) -> None:
        for metric in (
            group for group in self.groups if isinstance(group, MetricGroup)
        ):
            for ref in metric.attributes:
                attribute = self.attributes[ref.ref]

                self.assertEqual(
                    attribute.annotations["galadril.cardinality"], "bounded"
                )
                self.assertEqual(
                    attribute.annotations["galadril.classification"],
                    "operational",
                )
                assert isinstance(attribute.type, EnumDefinition)
                self.assertLessEqual(len(attribute.type.members), 32)

    def test_intake_dimensions_have_closed_wire_values(self) -> None:
        expected = {
            "engine": "jvm native",
            "family": "infrastructure industrial edge earth transport finance plugin",
            "state": "active failed suspended pending",
            "event": (
                "reconnect saturated admitted denied delivered rejected failed probe"
            ),
            "operation": (
                "binding notification inspect read resolve prepare reserve "
                "reject complete transfer publish commit"
            ),
            "outcome": "success denied rejected absent retry error",
        }
        for key, values in expected.items():
            with self.subTest(dimension=key):
                enum = self.attributes[f"galadril.intake.{key}"].type
                assert isinstance(enum, EnumDefinition)
                self.assertCountEqual(
                    [member.id for member in enum.members], values.split()
                )
                for member in enum.members:
                    if member.value is not None:
                        self.assertEqual(member.id, member.value)

    def test_intake_metrics_have_exact_instruments_units_and_dimensions(
        self,
    ) -> None:
        engine = "galadril.intake.engine"
        family = "galadril.intake.family"
        operation = "galadril.intake.operation"
        outcome = "galadril.intake.outcome"
        expected = {
            "galadril.intake.connector.duration": (
                "histogram",
                "s",
                [engine, family, outcome],
            ),
            "galadril.intake.connector.routes": (
                "gauge",
                "{route}",
                [engine, "galadril.intake.state"],
            ),
            "galadril.intake.connector.events": (
                "counter",
                "{event}",
                [engine, family, "galadril.intake.event"],
            ),
            "galadril.intake.operation.duration": (
                "histogram",
                "s",
                [engine, operation, outcome],
            ),
            "galadril.intake.route.duration": (
                "histogram",
                "s",
                [engine, outcome],
            ),
            "galadril.intake.heap.used": ("gauge", "By", [engine]),
            "galadril.intake.heap.committed": ("gauge", "By", [engine]),
        }
        metrics = [
            group
            for group in self.groups
            if isinstance(group, MetricGroup)
            and group.metric_name.startswith("galadril.intake.")
        ]
        self.assertCountEqual([m.metric_name for m in metrics], expected)
        for metric in metrics:
            with self.subTest(metric=metric.metric_name):
                instrument, unit, dimensions = expected[metric.metric_name]
                self.assertEqual(metric.instrument, instrument)
                self.assertEqual(metric.unit, unit)
                self.assertCountEqual(
                    [ref.ref for ref in metric.attributes], dimensions
                )
                for ref in metric.attributes:
                    self.assertEqual(ref.requirement_level, "required")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
