"""Decode authorized GOL rows at the scientific model boundary."""

from abc import abstractmethod
from typing import Annotated, Protocol

from galadril_inference.partition.contracts import Plan, Snapshot
from galadril_ontology import GolLease
from jsonschema import Draft202012Validator
from pydantic import Field, JsonValue, TypeAdapter

_ROWS = TypeAdapter(
    Annotated[list[dict[str, JsonValue]], Field(min_length=1, max_length=16384)]
)


class _RowValidator(Protocol):
    @abstractmethod
    def validate(self, instance: object, /) -> None:
        """Raise a schema validation error for an inadmissible GOL row."""


def _validator(schema: dict[str, JsonValue]) -> _RowValidator:
    return Draft202012Validator(schema)


def _cell(value: JsonValue, field: JsonValue) -> JsonValue:
    """Decode only identities and exact numbers already checked by GOL's schema."""
    kind = field.get("type") if isinstance(field, dict) else None
    if not isinstance(kind, str):
        raise ValueError("Missing GOL field type")
    if kind.startswith("Option<"):
        kind = kind[7:-1]
    if isinstance(value, str) and kind in (
        "I8",
        "I16",
        "I32",
        "I64",
        "I128",
        "U8",
        "U16",
        "U32",
        "U64",
        "U128",
    ):
        return int(value)
    if kind.startswith("Ref<") and isinstance(value, dict):
        return value.get("id")
    if kind.startswith("List<Ref<") and isinstance(value, list):
        return [
            item.get("id") if isinstance(item, dict) else None for item in value
        ]
    return value


def project_snapshot(
    data: object, plan: Plan, lease: GolLease, selector: str
) -> Snapshot:
    """Validate all received properties before decoding the exact plan projection."""
    symbol = lease.symbol(selector)
    schema = lease.schemas.get(selector)
    if not symbol or not schema or not plan.fields <= symbol.properties.keys():
        raise ValueError("Missing GOL projection")
    if isinstance(data, str):
        data = data.encode()
    if not isinstance(data, bytes) or len(data) > 4_194_304:
        raise ValueError("Invalid source size")
    rows = _ROWS.validate_json(data, strict=True)
    validator = _validator(schema)
    fields = sorted(plan.fields)
    for index, row in enumerate(rows):
        if not row.keys() <= symbol.properties.keys():
            raise ValueError("Unauthorized property")
        validator.validate(row)
        rows[index] = {
            name: _cell(row.get(name), symbol.properties[name])
            for name in fields
        }
    return Snapshot.model_validate(rows)
