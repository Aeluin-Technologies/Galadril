"""Versioned presentation contracts attached to an approved plugin release."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Annotated, Literal
from unicodedata import category

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from galadril_plugin_sdk.analytics import FrontendAnalytics
from galadril_plugin_sdk.ontologies import LocalSymbol

type FrontendKind = Literal[
    "page",
    "settings",
    "navigation",
    "widget",
    "modal",
    "resource",
    "action",
    "selector",
    "parameter_editor",
    "form",
    "component",
]
type FrontendPermission = Literal["view", "ingest", "manage"]
type FrontendLayout = Literal[
    "stack",
    "grid",
    "tabs",
    "accordion",
    "drawer",
    "wizard",
    "table",
    "list",
    "cards",
]
type FrontendIcon = Literal[
    "settings", "document", "data", "connection", "chart"
]
type FrontendRoute = Annotated[str, Field(min_length=2, max_length=256)]
type Scalar = StrictStr | StrictBool | StrictInt | StrictFloat
type Number = StrictInt | StrictFloat
type FieldKind = Literal[
    "text",
    "password",
    "number",
    "boolean",
    "select",
    "resource",
    "email",
    "host",
    "integer",
    "textarea",
]

_ROUTE_SEGMENT = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_EXTERNAL_LOCATION = re.compile(r"(?i)(?:://|javascript:|data:|mailto:)")
_MAX_DESCRIPTOR_BYTES = 64 * 1024
_RESERVED_IDENTIFIERS = frozenset(
    {
        "__proto__",
        "activation_revision",
        "activationrevision",
        "capability",
        "capability_id",
        "capabilityid",
        "constructor",
        "issuer",
        "operation",
        "prototype",
        "revision",
        "tenant",
        "tenant_id",
        "tenantid",
        "user",
        "user_id",
        "userid",
        "version",
    }
)
_PROTECTED_ROUTES = frozenset({"account", "personalization", "oauth", "sso"})


def reserved_identifier(value: str) -> bool:
    """Check names reserved for object internals or the trusted envelope."""
    return value in _RESERVED_IDENTIFIERS


def _identifier(value: str) -> str:
    if _ROUTE_SEGMENT.fullmatch(value) is None or reserved_identifier(value):
        raise ValueError("Invalid or reserved frontend identifier")
    return value


type FrontendIdentifier = Annotated[str, AfterValidator(_identifier)]


def _route_segment(value: str) -> str:
    """Preserve the route boundary in validation errors for malformed segments."""
    try:
        return _identifier(value)
    except ValueError as error:
        raise ValueError("Invalid frontend route segment") from error


def _route_pattern(
    route: FrontendRoute, kind: FrontendKind, entry_id: str
) -> str:
    match route.split("/"):
        case ["", "settings", name] if kind == "settings" and name == entry_id:
            root, suffix = name, []
        case ["", "extensions", name, *parts]:
            root, suffix = name, parts
        case _:
            raise ValueError("Invalid frontend route namespace")
    _route_segment(root)
    if root in _PROTECTED_ROUTES:
        raise ValueError("Protected frontend route")
    pattern = route.split("/")[:3]
    parameters: set[str] = set()
    for part in suffix:
        if part.startswith(":"):
            parameter = _route_segment(part[1:])
            if parameter in parameters:
                raise ValueError("Repeated frontend route parameter")
            parameters.add(parameter)
            pattern.append(":")
        else:
            pattern.append(_route_segment(part))
    return "/".join(pattern)


def validate_plain_text(
    value: str,
    limit: int,
    *,
    multiline: bool = False,
    allow_blank: bool = False,
) -> str:
    """Validate bounded display text without interpreting markup or URLs."""
    if (
        not allow_blank
        and not value.strip()
        or len(value.encode("utf-8")) > limit
        or "<" in value
        or ">" in value
        or _EXTERNAL_LOCATION.search(value) is not None
        or any(
            category(character) == "Cc"
            and (not multiline or character not in "\r\n\t")
            for character in value
        )
    ):
        raise ValueError("Invalid frontend text")
    return value


def _short_label(value: str) -> str:
    return validate_plain_text(value, 160)


def _description(value: str) -> str:
    return validate_plain_text(value, 2048)


def _scalar(value: Scalar) -> Scalar:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Frontend numbers must be finite")
    if isinstance(value, str):
        validate_plain_text(value, 2048, multiline=True, allow_blank=True)
    return value


type Label = Annotated[str, AfterValidator(_short_label)]
type Description = Annotated[str, AfterValidator(_description)]
type BoundedScalar = Annotated[Scalar, AfterValidator(_scalar)]


class PresentationContract(BaseModel):
    """Close the wire shape of a presentation or installation contract."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        serialize_by_alias=True,
    )


class FrontendOption(PresentationContract):
    """One bounded value and display label for a static choice."""

    value: str = Field(min_length=1, max_length=256)
    label: Label

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str) -> str:
        """Choice tokens remain plain data."""
        return validate_plain_text(value, 256)


class FrontendCondition(PresentationContract):
    """Compare an existing non-credential field to a scalar."""

    field: FrontendIdentifier
    equals: BoundedScalar


class FrontendField(PresentationContract):
    """A field submitted by identifier to the entry's registered action."""

    id: FrontendIdentifier
    label: Label
    type: FieldKind
    required: StrictBool = False
    placeholder: Label | None = None
    options: tuple[FrontendOption, ...] = Field(default=(), max_length=64)
    options_action: FrontendIdentifier | None = Field(
        default=None, alias="optionsAction"
    )
    step: FrontendIdentifier | None = None
    group: FrontendIdentifier | None = None
    help: Description | None = None
    when: FrontendCondition | None = None
    min: Number | None = None
    max: Number | None = None
    default: BoundedScalar | None = None
    multiple: StrictBool = False
    context: StrictBool = False

    def accepts(self, value: Scalar) -> bool:
        """Check scalar types without interpreting or evaluating user input."""
        if self.type == "boolean":
            return type(value) is bool
        if self.type == "integer":
            return (
                type(value) is int
                or isinstance(value, float)
                and value.is_integer()
            )
        if self.type == "number":
            return type(value) in {int, float}
        return isinstance(value, str)

    @model_validator(mode="after")
    def validate_presentation(self) -> FrontendField:
        """Bind choice lists and defaults to their declared field types."""
        if self.type != "select" and self.options:
            raise ValueError("Only select fields may supply options")
        if self.type != "resource" and self.options_action is not None:
            raise ValueError("Only resource fields may name an options action")
        if self.multiple and self.type not in {"select", "resource"}:
            raise ValueError("Multiple selection requires a choice field")
        if self.context and (
            self.type == "password" or self.default is not None
        ):
            raise ValueError(
                "Context fields require a projected non-credential value"
            )
        option_values = {option.value for option in self.options}
        if len(option_values) != len(self.options):
            raise ValueError("Repeated frontend field options")
        bounds = self.min, self.max
        if any(value is not None for value in bounds) and (
            self.type not in {"integer", "number"}
            or not all(
                value is None
                or self.accepts(value)
                and (not isinstance(value, float) or math.isfinite(value))
                for value in bounds
            )
            or self.min is not None
            and self.max is not None
            and self.min > self.max
        ):
            raise ValueError("Invalid frontend numeric bounds")
        if self.default is not None:
            if (
                self.type == "password"
                or self.multiple
                or not self.accepts(self.default)
                or self.type == "select"
                and self.default not in option_values
            ):
                raise ValueError("Invalid frontend default")
            if isinstance(self.default, (int, float)) and (
                self.min is not None
                and self.default < self.min
                or self.max is not None
                and self.default > self.max
            ):
                raise ValueError("Frontend default is outside numeric bounds")
        return self


class FrontendResult(PresentationContract):
    """A display name for one scalar field of a registered action's response."""

    id: FrontendIdentifier
    label: Label
    hidden: StrictBool = False


class FrontendStep(PresentationContract):
    """One step of a host-rendered form."""

    id: FrontendIdentifier
    title: Label
    description: Description | None = None
    action: FrontendIdentifier | None = None
    when: FrontendCondition | None = None


class StudyText(PresentationContract):
    """Paired plain-language text in the two supported Studio locales."""

    en: Description
    fr: Description

    @field_validator("en", "fr")
    @classmethod
    def validate_direction(cls, value: str) -> str:
        """Reject bidirectional formatting overrides in quantitative metadata."""
        if re.search(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", value):
            raise ValueError("Invalid direction override")
        return value


class StudyRun(PresentationContract):
    """One approved numeric trajectory, in the study's common unit and calendar."""

    id: FrontendIdentifier
    name: StudyText
    note: StudyText
    values: tuple[Annotated[Number, Field(ge=-1e12, le=1e12)], ...] = Field(
        min_length=1, max_length=64
    )


class StudyDetail(PresentationContract):
    """One comparable specification field, in the same order as the runs."""

    name: StudyText
    values: tuple[StudyText, ...] = Field(min_length=1, max_length=12)


class FrontendStudy(PresentationContract):
    """Release-owned reference data. A linear response permits signed scaling by at most two."""

    id: FrontendIdentifier
    title: StudyText
    context: StudyText
    assumptions: StudyText
    uncertainty: StudyText
    unit: StudyText
    source: StudyText
    periods: tuple[
        Annotated[str, Field(pattern=r"^[A-Za-z0-9+._/-]{1,32}$")], ...
    ] = Field(min_length=1, max_length=64)
    runs: tuple[StudyRun, ...] = Field(min_length=1, max_length=12)
    details: tuple[StudyDetail, ...] = Field(default=(), max_length=16)
    linear: StrictBool = False

    @model_validator(mode="after")
    def validate_alignment(self) -> FrontendStudy:
        """Prevent ambiguous or ragged comparisons."""
        if (
            len(set(self.periods)) != len(self.periods)
            or len({run.id for run in self.runs}) != len(self.runs)
            or any(len(run.values) != len(self.periods) for run in self.runs)
            or any(
                len(detail.values) != len(self.runs) for detail in self.details
            )
        ):
            raise ValueError("Invalid study alignment")
        return self


def _no_studies(studies: tuple[FrontendStudy, ...]) -> bool:
    return not studies


class FrontendEntry(PresentationContract):
    """Presentation metadata for one page, action, field editor or surface."""

    id: FrontendIdentifier
    kind: FrontendKind
    title: Label
    route: FrontendRoute | None = None
    aliases: tuple[FrontendRoute, ...] = Field(default=(), max_length=8)
    description: Description | None = None
    fields: tuple[FrontendField, ...] = Field(default=(), max_length=32)
    action: FrontendIdentifier | None = None
    action_label: Label | None = Field(default=None, alias="actionLabel")
    results: tuple[FrontendResult, ...] = Field(default=(), max_length=32)
    layout: FrontendLayout | None = None
    studies: tuple[FrontendStudy, ...] = Field(
        default=(), max_length=24, exclude_if=_no_studies
    )
    icon: FrontendIcon | None = None
    children: tuple[FrontendIdentifier, ...] = Field(default=(), max_length=64)
    steps: tuple[FrontendStep, ...] = Field(default=(), max_length=12)
    load_action: FrontendIdentifier | None = Field(
        default=None, alias="loadAction"
    )
    target: FrontendIdentifier | None = None
    when: FrontendCondition | None = None

    def route_patterns(self) -> set[str]:
        """Resolve local routes and reject equivalent route templates."""
        if self.route is None and self.aliases:
            raise ValueError("Frontend route aliases require a route")
        patterns = tuple(
            _route_pattern(route, self.kind, self.id)
            for route in (self.route, *self.aliases)
            if route is not None
        )
        if len(set(patterns)) != len(patterns):
            raise ValueError("Repeated frontend route")
        return set(patterns)

    @property
    def has_credentials(self) -> bool:
        """The host must keep credential fields in a separate prompt."""
        return any(field.type == "password" for field in self.fields)

    def action_references(self) -> set[str]:
        """Return the host actions referenced from any part of the entry."""
        return {
            reference
            for reference in (
                self.action,
                self.load_action,
                *(field.options_action for field in self.fields),
                *(step.action for step in self.steps),
            )
            if reference is not None
        }

    @model_validator(mode="after")
    def validate_references(self) -> FrontendEntry:
        """Validate local form references without submitting any action."""
        self.route_patterns()
        if self.studies and (
            self.kind != "page"
            or self.action_references()
            or self.fields
            or self.children
            or self.results
            or self.steps
            or self.target
            or self.layout
            or self.when
            or self.action_label
            or len({study.id for study in self.studies}) != len(self.studies)
        ):
            raise ValueError("Studies require a dedicated read-only page")
        fields = {field.id: field for field in self.fields}
        steps = {step.id: step for step in self.steps}
        if len(fields) != len(self.fields) or len(steps) != len(self.steps):
            raise ValueError("Repeated frontend field or step identifiers")
        if len({result.id for result in self.results}) != len(self.results):
            raise ValueError("Repeated frontend result identifiers")
        if len(set(self.children)) != len(self.children):
            raise ValueError("Repeated frontend child")
        known_fields: dict[str, FrontendField] = {}
        for field in self.fields:
            if field.step is not None and field.step not in steps:
                raise ValueError("Unknown frontend step")
            if field.type == "password":
                step = steps.get(field.step) if field.step is not None else None
                if self.action is None and (
                    step is None or step.action is None
                ):
                    raise ValueError(
                        "Credential prompt requires an explicit action"
                    )
            self._validate_condition(field.when, known_fields)
            known_fields[field.id] = field
        for step in self.steps:
            self._validate_condition(step.when, fields)
        return self

    def validate_visibility(self, projected: set[str]) -> None:
        """Only read local fields and declared projections from parent entries."""
        if self.when is None:
            return
        fields = {field.id: field for field in self.fields}
        if self.when.field not in projected or self.when.field in fields:
            self._validate_condition(self.when, fields)

    @staticmethod
    def _validate_condition(
        condition: FrontendCondition | None,
        fields: dict[str, FrontendField],
    ) -> None:
        if condition is None:
            return
        selected = fields.get(condition.field)
        if (
            selected is None
            or selected.type == "password"
            or selected.multiple
            or not selected.accepts(condition.equals)
        ):
            raise ValueError("Invalid frontend visibility condition")


def _validate_composition(entries: dict[str, FrontendEntry]) -> None:
    references: dict[str, tuple[str, ...]] = {}
    incoming: Counter[str] = Counter()
    for entry in entries.values():
        for child in entry.children:
            nested = entries.get(child)
            if nested is None or nested.has_credentials:
                raise ValueError("Invalid frontend child")
        target = entries.get(entry.target) if entry.target is not None else None
        if entry.target is not None and (
            target is None
            or target.has_credentials
            and target.route is None
            and target.kind != "modal"
        ):
            raise ValueError("Invalid frontend target")
        references[entry.id] = entry.children + (
            (entry.target,) if entry.target is not None else ()
        )
        incoming.update(references[entry.id])

    expanded = 0
    projections: dict[str, set[str]] = {}

    def visit(
        identifier: str, ancestors: frozenset[str], projected: set[str]
    ) -> None:
        nonlocal expanded
        expanded += 1
        if len(ancestors) >= 5 or expanded > 64 or identifier in ancestors:
            raise ValueError("Frontend layout exceeds composition limits")
        projections.setdefault(identifier, set()).update(projected)
        path = ancestors | {identifier}
        available = projected | {
            result.id for result in entries[identifier].results
        }
        for child in references[identifier]:
            visit(child, path, available)

    roots = tuple(
        identifier for identifier in entries if not incoming[identifier]
    )
    # A cycle disconnected from any top-level entry also needs to fail.
    for root in roots:
        visit(root, frozenset(), set())
    if len(projections) != len(entries):
        raise ValueError("Cyclic frontend layout")
    for identifier, projected in projections.items():
        entries[identifier].validate_visibility(projected)


type VaultKind = Literal["secret", "credential", "private", "restricted"]
type VaultPurpose = Literal[
    "create",
    "update",
    "human_read",
    "service_use",
    "document_inject",
    "export",
    "transmit",
    "model",
    "revoke",
    "delete",
    "rotate",
]


class VaultRequirement(PresentationContract):
    """Request a host-managed slot without embedding secrets or credentials."""

    slot: FrontendIdentifier
    kind: VaultKind
    purposes: tuple[VaultPurpose, ...] = Field(min_length=1, max_length=11)
    retention_days: StrictInt = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def unique_purposes(self) -> VaultRequirement:
        """Each purpose must be explicit and independently authorized."""
        if len(set(self.purposes)) != len(self.purposes):
            raise ValueError("Repeated vault purpose")
        return self


def _absent_digest_field(value: object) -> bool:
    """Keep manifests without digest verification byte-compatible with prior releases."""
    return value is None


class DocumentImportRule(PresentationContract):
    """Allow a host to propose one kind of Library link, without granting access."""

    capability_id: str = Field(
        max_length=128, pattern=r"^[a-z][a-z0-9_]*(?:[.][a-z][a-z0-9_]*)+$"
    )
    version: str = Field(pattern=r"^[A-Za-z0-9._+-]{1,64}$")
    symbol: LocalSymbol
    target: LocalSymbol
    source_digest_field: LocalSymbol | None = Field(
        default=None, exclude_if=_absent_digest_field
    )


def _eligible_field(name: str, slots: set[str]) -> bool:
    folded = name.lower().replace("_", "")
    return (
        name.lower() not in slots
        and folded not in {"id", "userid", "documentid", "fileid"}
        and not any(
            part in folded
            for part in (
                "actor",
                "tenant",
                "owner",
                "workspace",
                "installation",
                "principal",
                "credential",
                "token",
                "password",
                "passphrase",
                "secret",
                "vault",
                "apikey",
                "privatekey",
            )
        )
    )


type QuestionName = Annotated[
    str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
]


class ModelQuestion(PresentationContract):
    """Fixed ground proposition for one explicitly approved status transfer."""

    root: LocalSymbol
    name: QuestionName
    program: QuestionName
    predicate: QuestionName
    arguments: tuple[QuestionName, ...] = Field(min_length=1, max_length=8)


class BusinessContext(PresentationContract):
    """Bound the requested projection of an independently authorized GOL package."""

    version: StrictInt = Field(ge=1, le=1)
    ontology_id: str = Field(
        max_length=128, pattern=r"^[a-z][a-z0-9_]*(?:[.][a-z][a-z0-9_]*)+$"
    )
    roots: tuple[LocalSymbol, ...] = Field(min_length=1, max_length=64)
    relations: tuple[LocalSymbol, ...] = Field(default=(), max_length=64)
    documents: StrictBool
    max_nodes: StrictInt = Field(ge=1, le=64)
    disclosable_fields: dict[
        LocalSymbol,
        Annotated[tuple[LocalSymbol, ...], Field(min_length=1, max_length=16)],
    ] = Field(alias="model_fields", default_factory=dict, max_length=64)
    model_questions: tuple[ModelQuestion, ...] = Field(
        default=(), max_length=16
    )
    document_imports: tuple[DocumentImportRule, ...] = Field(
        default=(), max_length=16
    )
    vault: tuple[VaultRequirement, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def unique_names(self) -> BusinessContext:
        """Keep entity and relation names disjoint and vault slots unambiguous."""
        rules = {
            (r.capability_id, r.version, r.symbol, r.target)
            for r in self.document_imports
        }
        if len(rules) != len(self.document_imports) or any(
            not self.documents or rule.target not in self.roots
            for rule in self.document_imports
        ):
            raise ValueError("Invalid document import")
        slots = {entry.slot.lower() for entry in self.vault}
        for root, fields in self.disclosable_fields.items():
            if (
                root not in self.roots
                or len(set(fields)) != len(fields)
                or not all(_eligible_field(name, slots) for name in fields)
            ):
                raise ValueError("Invalid model field declaration")
        selected: set[tuple[str, str]] = set()
        for question in self.model_questions:
            key = (question.root, question.name)
            if (
                question.root not in self.roots
                or key in selected
                or question.name
                in self.disclosable_fields.get(question.root, ())
                or not _eligible_field(question.name, slots)
            ):
                raise ValueError("Invalid model question declaration")
            selected.add(key)
        symbols = self.roots + self.relations
        if len(set(symbols)) != len(symbols):
            raise ValueError("Repeated business context symbol")
        if len({item.slot for item in self.vault}) != len(self.vault):
            raise ValueError("Repeated vault slot")
        return self


class FrontendDescriptor(PresentationContract):
    """One capability's requested Studio contributions and action allowlist."""

    version: Literal[1]
    entries: tuple[FrontendEntry, ...] = Field(max_length=64)
    actions: tuple[FrontendIdentifier, ...] = Field(max_length=64)
    permission: FrontendPermission
    business_context: BusinessContext | None = None
    analytics: FrontendAnalytics | None = None

    @field_validator("version", mode="before")
    @classmethod
    def validate_version(cls, version: object) -> object:
        """Reject booleans and floating-point versions at the wire boundary."""
        if type(version) is not int:
            raise ValueError("Invalid frontend contract version")
        return version

    @model_validator(mode="after")
    def validate_contributions(self) -> FrontendDescriptor:
        """Resolve declared references, limits and actions as a closed graph."""
        actions = set(self.actions)
        entries = {entry.id: entry for entry in self.entries}
        if not entries and (self.analytics is None or actions):
            raise ValueError("Missing frontend entries")
        if self.analytics:
            for dashboard in self.analytics.dashboards:
                _identifier(dashboard.id)
        if len(actions) != len(self.actions):
            raise ValueError("Repeated frontend action identifiers")
        if len(entries) != len(self.entries):
            raise ValueError("Repeated frontend entry identifiers")
        routes: set[str] = set()
        for entry in self.entries:
            if entry.action_references() & {
                "consent_begin",
                "consent_complete",
                "consent_providers",
            }:
                raise ValueError(
                    "Host consent actions cannot be used in a presentation"
                )
            if entry.action_references() - actions:
                raise ValueError(
                    "Frontend entry references an undeclared action"
                )
            patterns = entry.route_patterns()
            if routes & patterns:
                raise ValueError("Repeated frontend route")
            routes.update(patterns)
        _validate_composition(entries)
        if (
            len(
                self.model_dump_json(
                    exclude_none=True, exclude_defaults=True
                ).encode("utf-8")
            )
            > _MAX_DESCRIPTOR_BYTES
        ):
            raise ValueError("Frontend descriptor exceeds size limit")
        return self
