"""Inert analytics templates. Only the host can supply observation selectors."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

type Visualization = Literal[
    "pivot", "chart", "map", "graph", "table", "slicer", "metric"
]


def _name(value: str) -> str:
    if value in ("__proto__", "prototype", "constructor"):
        raise ValueError("Reserved analytics name")
    return value


type Name = Annotated[
    str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$"), AfterValidator(_name)
]


def _label(value: str) -> str:
    if not value.strip() or re.search(
        r"[<>\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]|://|javascript:|data:",
        value,
        re.I,
    ):
        raise ValueError("Invalid analytics label")
    return value


type Label = Annotated[str, Field(max_length=120), AfterValidator(_label)]
type Unit = Annotated[str, Field(max_length=32), AfterValidator(_label)]


class _Template(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        serialize_by_alias=True,
    )

    @field_validator("*", mode="before")
    @classmethod
    def _no_nulls(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit unused template fields")
        return value


_STUDY_FIELDS = frozenset(
    "@study." + key
    for key in (
        "run",
        "graph",
        "kind",
        "source",
        "target",
        "method",
        "status",
        "detail",
        "scale",
        "lag",
        "samples",
        "value",
        "lower",
        "upper",
        "probability",
    )
)


class SourceProjection(_Template):
    """Describe a source family and field aliases without selecting any data."""

    kind: Literal["instances", "events", "history", "pipeline", "causal"]
    fields: tuple[str, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def validate_aliases(self) -> SourceProjection:
        """Reserve one projection name per local field."""
        if any(
            len(field) > 512
            or not re.fullmatch(
                r"(?:[A-Za-z_][A-Za-z0-9_]{0,62}=)?@?[A-Za-z0-9_.]+",
                field,
            )
            for field in self.fields
        ) or len(self.aliases()) != len(self.fields):
            raise ValueError("Invalid analytics projection")
        if self.uses_table():
            self._check_table()
        selectors = tuple(field.split("=")[-1] for field in self.fields)
        if any(s.startswith("@study.") for s in selectors):
            if self.kind != "causal" or any(
                s != "@id" and s not in _STUDY_FIELDS for s in selectors
            ):
                raise ValueError("Expected one investigation record per row")
        return self

    def uses_table(self) -> bool:
        """Return whether this source projects an analytical report table."""
        return any("=@table." in field for field in self.fields)

    def _check_table(self) -> None:
        if self.kind != "pipeline":
            raise ValueError("Result tables require a pipeline")
        tables: set[str] = set()
        for field in self.fields:
            key = field.partition("=")[2]
            if key in {"@step", "@observed_ms", "@id"}:
                continue
            match = re.fullmatch(
                r"@table[.]((?:[0-9a-f]{32}[.])?[a-zA-Z_][a-zA-Z0-9_]{0,127})[.][a-zA-Z_][a-zA-Z0-9_]{0,127}",
                key,
            )
            if (
                match is None
                or ".scenario_" in match[1]
                or ".decision_" in match[1]
            ):
                raise ValueError("Expected one result table per source")
            tables.add(match[1])
        if len(tables) != 1:
            raise ValueError("Incompatible result table grains")

    def aliases(self) -> set[str]:
        """Return the names produced after host projection."""
        return {field.partition("=")[0] for field in self.fields}


class _Named(_Template):
    id: Name
    label: Label


class AnalyticalSource(_Named):
    """Declare one unit of observation for a host-bound source."""

    grain: Name
    input: SourceProjection


class AnalyticalField(_Named):
    """A projected dimension or scalar associated with a source."""

    source: Name
    kind: Literal[
        "text", "boolean", "decimal", "integer", "timestamp", "relation"
    ]
    unit: Unit | None = None
    many: StrictBool | None = None
    semantic: Name | None = None


class AnalyticalMeasure(_Named):
    """Aggregate a field within its declared grain."""

    source: Name
    field: Name
    op: Literal[
        "count", "distinct", "sum", "mean", "ratio", "min", "max", "median"
    ]
    denominator: Name | None = None
    unit: Unit | None = None
    role: (
        Literal[
            "observed",
            "forecast",
            "lower",
            "upper",
            "discovery",
            "causal",
            "simulated",
            "evaluated",
        ]
        | None
    ) = None
    non_additive: tuple[Name, ...] | None = Field(
        default=None, alias="nonAdditive", max_length=96
    )

    def validate_operands(self, fields: dict[str, AnalyticalField]) -> None:
        """Check source, units and denominator against the local field graph."""
        field = fields.get(self.field)
        dimensions = self.non_additive or ()
        if (
            not field
            or field.source != self.source
            or len(set(dimensions)) != len(dimensions)
            or not set(dimensions) <= fields.keys()
            or (self.op == "ratio") != (self.denominator is not None)
        ):
            raise ValueError("Invalid analytics measure")
        if self.op in ("count", "distinct"):
            if self.unit not in (None, "count") or self.role in (
                "lower",
                "upper",
            ):
                raise ValueError("Invalid analytics count")
            return
        numeric = {"decimal", "integer"}
        if field.kind not in numeric:
            raise ValueError("Expected numeric analytics operand")
        if self.denominator is not None:
            other = fields.get(self.denominator)
            if (
                not other
                or other.source != self.source
                or other.kind not in numeric
                or other.unit != field.unit
                or self.unit not in (None, "1")
            ):
                raise ValueError("Incompatible analytics denominator")
        elif self.unit is not None and field.unit != self.unit:
            raise ValueError("Incompatible analytics unit")


class AnalyticalHierarchy(_Named):
    """An ordered drill path within a single source."""

    levels: tuple[Name, ...] = Field(min_length=2, max_length=8)

    def validate_levels(self, fields: dict[str, AnalyticalField]) -> None:
        """Resolve every level at the same grain."""
        levels = self.levels
        if (
            len(set(levels)) != len(levels)
            or not set(levels) <= fields.keys()
            or len({fields[k].source for k in levels}) != 1
        ):
            raise ValueError("Invalid analytics hierarchy")


class AnalyticalRelation(_Template):
    """Declare the cardinality of a cross-source relationship."""

    id: Name
    origin: Name = Field(alias="from")
    to: Name
    cardinality: Literal["oneToOne", "manyToOne", "manyToMany"]

    def validate_join(self, fields: dict[str, AnalyticalField]) -> None:
        """Require compatible endpoints, units and cardinality."""
        left, right = fields.get(self.origin), fields.get(self.to)
        if (
            not left
            or not right
            or left.source == right.source
            or left.unit != right.unit
            or left.kind != right.kind
            and {left.kind, right.kind} != {"text", "relation"}
            or self.cardinality != "manyToMany"
            and (left.many or right.many)
        ):
            raise ValueError("Invalid analytics relation")


class AnalyticalWidget(_Template):
    """Describe a visualization implemented and rendered by the host."""

    id: Name
    title: Label
    kind: Visualization
    rows: tuple[Name, ...] = Field(max_length=8)
    columns: tuple[Name, ...] = Field(max_length=8)
    measures: tuple[Name, ...] = Field(max_length=32)
    group: Name | None = None
    mode: Literal["filter", "highlight", "scope", "independent"] | None = None
    width: StrictInt | None = Field(default=None, ge=1, le=12)

    @model_validator(mode="after")
    def validate_shape(self) -> AnalyticalWidget:
        """Validate the axis and measure requirements of the chosen renderer."""
        if (
            self.kind in ("chart", "pivot", "metric")
            and not self.measures
            or self.kind == "chart"
            and not self.rows
            or self.kind == "metric"
            and (self.rows or self.columns)
            or self.kind == "slicer"
            and len(self.rows) != 1
            or self.kind in ("graph", "map")
            and len(self.rows) < 2
        ):
            raise ValueError("Invalid analytics layout")
        return self

    def validate_bindings(
        self, fields: dict[str, AnalyticalField], measures: set[str]
    ) -> None:
        """Resolve display axes and measures against the catalogue."""
        axes = self.rows + self.columns
        if (
            not set(axes) <= fields.keys()
            or not set(self.measures) <= measures
            or len(set(axes)) != len(axes)
            or len(set(self.measures)) != len(self.measures)
        ):
            raise ValueError("Invalid analytics widget")


class DashboardTemplate(_Template):
    """A versioned analytical definition without state or storage coordinates."""

    version: StrictInt = Field(ge=1, le=1)
    title: Label
    group: Name | None = None
    sources: tuple[AnalyticalSource, ...] = Field(min_length=1, max_length=8)
    fields: tuple[AnalyticalField, ...] = Field(min_length=1, max_length=96)
    measures: tuple[AnalyticalMeasure, ...] = Field(min_length=1, max_length=32)
    hierarchies: tuple[AnalyticalHierarchy, ...] | None = Field(
        default=None, max_length=12
    )
    relations: tuple[AnalyticalRelation, ...] | None = Field(
        default=None, max_length=12
    )
    widgets: tuple[AnalyticalWidget, ...] = Field(min_length=1, max_length=24)

    @model_validator(mode="after")
    def validate_graph(self) -> DashboardTemplate:
        """Resolve local aliases and reject foreign or ambiguous references."""
        fields = {field.id: field for field in self.fields}
        sources = {source.id for source in self.sources}
        measures = {measure.id for measure in self.measures}
        for items in (
            self.sources,
            self.fields,
            self.measures,
            self.widgets,
            self.relations or (),
            self.hierarchies or (),
        ):
            if len({item.id for item in items}) != len(items):
                raise ValueError("Duplicate analytics identifier")
        if any(
            field.source not in sources
            or field.many
            and field.kind != "relation"
            for field in self.fields
        ):
            raise ValueError("Invalid analytics field")
        for source in self.sources:
            semantics = [
                f.semantic
                for f in self.fields
                if f.source == source.id and f.semantic is not None
            ]
            if len(set(semantics)) != len(semantics):
                raise ValueError("Ambiguous analytical field")
            if source.input.aliases() != {
                f.id for f in self.fields if f.source == source.id
            }:
                raise ValueError("Unbound analytics field")
        simulated = {
            s.id
            for s in self.sources
            if any("=@table.scenario_" in f for f in s.input.fields)
        }
        evaluated = {
            s.id
            for s in self.sources
            if any("=@table.decision_" in f for f in s.input.fields)
        }
        for measure in self.measures:
            measure.validate_operands(fields)
            if measure.role is not None and (measure.role == "evaluated") != (
                measure.source in evaluated
            ):
                raise ValueError("Incompatible decision role")
            if measure.role is not None and (measure.role == "simulated") != (
                measure.source in simulated
            ):
                raise ValueError("Incompatible simulation role")
        for hierarchy in self.hierarchies or ():
            hierarchy.validate_levels(fields)
        for relation in self.relations or ():
            relation.validate_join(fields)
        for widget in self.widgets:
            widget.validate_bindings(fields, measures)
        return self


type ProcessParameter = (
    StrictBool
    | Annotated[StrictInt, Field(ge=-9007199254740991, le=9007199254740991)]
    | Annotated[
        StrictFloat,
        Field(ge=-9007199254740991, le=9007199254740991, allow_inf_nan=False),
    ]
    | Annotated[str, Field(max_length=128), AfterValidator(_label)]
)


class ProcessRole(_Template):
    """Bind one ordered method argument to a GOL field name."""

    role: Name
    field: Name
    optional: StrictBool


class ProcessTransition(_Template):
    """One permitted directly-following pair in the expected process."""

    source: Label
    target: Label

    @model_validator(mode="after")
    def check_labels(self) -> ProcessTransition:
        """Reserve the transition list delimiter and reject ambiguous labels."""
        if any("," in x or x.strip() != x for x in (self.source, self.target)):
            raise ValueError("Invalid process transition")
        return self


class ProcessTemplate(_Template):
    """Reviewable analysis settings. Model installation and data admission belong to the host."""

    method: Annotated[str, Field(max_length=128)]
    version: Annotated[
        str, Field(pattern=r"^[0-9]{1,6}[.][0-9]{1,6}[.][0-9]{1,6}$")
    ]
    roles: tuple[ProcessRole, ...] = Field(min_length=1, max_length=32)
    parameters: dict[Name, ProcessParameter] = Field(max_length=16)
    transitions: tuple[ProcessTransition, ...] = Field(max_length=32)

    @model_validator(mode="after")
    def check_method(self) -> ProcessTemplate:
        """Check model identity and ordered field bindings before approval."""
        parts = self.method.split(".")
        if len(parts) < 2 or any(
            not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]{0,62}", _name(part))
            for part in parts
        ):
            raise ValueError("Invalid process method")
        flags = tuple(item.optional for item in self.roles)
        if (
            all(flags)
            or tuple(sorted(flags)) != flags
            or len({item.role for item in self.roles}) != len(self.roles)
            or len(set(self.features())) != len(self.roles)
            or len(set(self.transitions)) != len(self.transitions)
        ):
            raise ValueError("Ambiguous process bindings")
        self.discovery_parameters()
        return self

    def features(self) -> tuple[str, ...]:
        """Return feature names in the method's declared order."""
        return tuple(item.field for item in self.roles)

    def discovery_parameters(self) -> dict[str, ProcessParameter]:
        """Render discovery settings without choosing a source, scope or action."""
        if self.parameters.keys() & {"optional", "expected"}:
            raise ValueError("Reserved process parameter")
        result = dict(self.parameters)
        if optional := ",".join(
            item.role for item in self.roles if item.optional
        ):
            result["optional"] = optional
        if self.transitions:
            result["expected"] = ",".join(
                f"{item.source}>{item.target}" for item in self.transitions
            )
        if len(result) > 16 or any(
            isinstance(v, str) and len(v) > 128 for v in result.values()
        ):
            raise ValueError("Process settings exceed discovery limits")
        return result


class AnalyticalDashboard(_Template):
    """A named dashboard scoped to one approved capability release."""

    id: str
    definition: DashboardTemplate
    process: ProcessTemplate | None = None

    @model_validator(mode="after")
    def check_result(self) -> AnalyticalDashboard:
        """Require a typed process result projection when a method is proposed."""
        if self.process and not any(
            s.input.uses_table() for s in self.definition.sources
        ):
            raise ValueError("Missing process result contract")
        return self


class FrontendAnalytics(_Template):
    """Bounded catalogue of inert dashboards and their host visualization kinds."""

    visualizations: tuple[Visualization, ...] = Field(
        min_length=1, max_length=7
    )
    dashboards: tuple[AnalyticalDashboard, ...] = Field(
        min_length=1, max_length=8
    )

    @model_validator(mode="after")
    def validate_catalogue(self) -> FrontendAnalytics:
        """Every widget must use one of the declared visualizations."""
        if (
            len(set(self.visualizations)) != len(self.visualizations)
            or len({item.id for item in self.dashboards})
            != len(self.dashboards)
            or any(
                widget.kind not in self.visualizations
                for item in self.dashboards
                for widget in item.definition.widgets
            )
        ):
            raise ValueError("Invalid analytics catalogue")
        return self
