"""Business predicates are bounded and cannot select arbitrary payload paths."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PrivateAttr,
    model_validator,
)


class BusinessCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    field: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    operator: Literal["equals", "contains", "starts_with", "not_equals"]
    value: str = Field(min_length=1, max_length=2048)
    _normalized: str = PrivateAttr(default="")

    @model_validator(mode="after")
    def normalize_comparison(self) -> BusinessCondition:
        """Normalize rule values once instead of on each streaming event."""
        if not self.value.strip():
            raise ValueError("Condition value required")
        self._normalized = self.value.casefold()
        return self

    def matches(self, actual: JsonValue) -> bool:
        """Check all value types before accepting a match from any candidate."""
        values = actual if isinstance(actual, list) else (actual,)
        if not values:
            return False

        matched = False
        for value in values:
            if not isinstance(value, str):
                return False
            if matched:
                continue
            candidate = value[:65536].casefold()
            if self.operator in {"equals", "not_equals"}:
                matched = candidate == self._normalized
            elif self.operator == "contains":
                matched = self._normalized in candidate
            else:
                matched = candidate.startswith(self._normalized)

        return not matched if self.operator == "not_equals" else matched


class ConditionParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["route", "filter"] = "filter"
    conditions: tuple[BusinessCondition, ...] = Field(
        min_length=1, max_length=16
    )
    match_branch: str = Field(default="match", min_length=1, max_length=128)
    default_branch: str = Field(default="other", min_length=1, max_length=128)

    def matches(self, payload: Mapping[str, JsonValue]) -> bool:
        """Missing fields fail closed, including negative comparisons."""
        record = payload.get("record")
        raw = record.get("raw_payload") if isinstance(record, dict) else None
        metadata = raw.get("metadata") if isinstance(raw, dict) else None
        if not isinstance(raw, dict):
            return False
        for condition in self.conditions:
            if condition.field == "body":
                actual = raw.get("content")
            else:
                fields = (
                    metadata.get("condition_fields_v1")
                    if isinstance(metadata, dict)
                    else None
                )
                actual = (
                    fields.get(condition.field)
                    if isinstance(fields, dict)
                    else None
                )
            if not condition.matches(actual):
                return False
        return True
