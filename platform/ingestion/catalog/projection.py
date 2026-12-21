"""Project two digest-pinned Apache resources into inert discovery metadata."""

import hashlib
import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Annotated, Literal, cast
from zipfile import ZipFile

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

CAMEL = "4.18.5"
KAMELETS = "4.18.3"
VERSION = f"camel-{CAMEL}-kamelets-{KAMELETS}-v1"
CATALOG_SHA = "b2522ff5687545f66b113d6ef6bf35d8e33ca24ccd0a638890cab9cefe09d38f"
KAMELETS_SHA = (
    "49d0723789a0bf2eca3e19ee94b04ae9b96a3ade082ecdf48f52045596a9753b"
)

type Kind = Literal[
    "array",
    "binary",
    "boolean",
    "duration",
    "enum",
    "integer",
    "number",
    "object",
    "string",
]
type Name = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9._-]{1,96}$")]
_SENSITIVE = re.compile(
    r"password|passphrase|passwd|secret|token|key|credential|certificat|"
    r"authorization|username|connectionString|proxyAuth|"
    r"accountName|clientId|accessId|uri$|url$",
    re.IGNORECASE,
)


class _Metadata(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class _Option(_Metadata):
    type: Kind | Literal["long"]
    required: bool = False
    secret: bool = False
    format: str = ""
    descriptors: list[str] = Field(default_factory=list, alias="x-descriptors")


class _Component(_Metadata):
    scheme: str
    title: str
    description: str
    version: str


class _Document(_Metadata):
    component: _Component
    properties: dict[Name, _Option]


class _Identity(_Metadata):
    name: str
    labels: dict[str, str]
    annotations: dict[str, str]


class _Kamelet(_Metadata):
    kind: Literal["Kamelet"]
    metadata: _Identity
    spec: dict[str, object]


class _Definition(_Metadata):
    title: str
    description: str
    required: list[Name] = Field(default_factory=list)
    properties: dict[Name, _Option]


class Parameter(_Metadata, extra="forbid"):
    """Schema hints only. Values and examples are never imported."""

    name: Name
    kind: Kind
    required: bool
    secret: bool


class Entry(_Metadata, extra="forbid"):
    """A discoverable component or source, independent of installation."""

    id: str = Field(pattern=r"^[a-z][a-z0-9+_-]{0,62}$")
    title: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=192)
    version: str
    parameters: list[Parameter] = Field(max_length=256)


def _display(text: str) -> str:
    first_line = text.strip().split("\n", 1)[0]
    summary = re.split(
        r"(?<=\.)\s+|\b(?:for example|e\.g\.|example:)",
        first_line,
        maxsplit=1,
        flags=re.I,
    )[0]
    if re.search(r"[<>\[\]{}`@=$]|://|\w+:\S|[^ -~]", summary):
        raise ValueError("Unsafe metadata summary")
    return " ".join(summary.split())


def _parameters(
    properties: dict[str, _Option], required: frozenset[str] = frozenset()
) -> list[Parameter]:
    if required.difference(properties):
        raise ValueError("Missing required property")
    return [
        Parameter(
            name=name,
            kind="integer" if item.type == "long" else item.type,
            required=item.required or name in required,
            secret=(
                item.secret
                or item.type == "binary"
                or item.format == "password"
                or "urn:camel:group:credentials" in item.descriptors
                or _SENSITIVE.search(name) is not None
            ),
        )
        for name, item in sorted(properties.items())
    ]


def component(raw: bytes) -> Entry:
    """Parse the endpoint schema, dropping Java bindings and configuration."""
    document = _Document.model_validate_json(raw)
    item = document.component
    if item.version != CAMEL:
        raise ValueError("Incompatible component version")
    return Entry(
        id=item.scheme,
        title=_display(item.title),
        description=_display(item.description),
        version=CAMEL,
        parameters=_parameters(document.properties),
    )


def source(raw: bytes) -> Entry | None:
    """Read the Kamelet definition only, excluding actions and sinks."""
    item = _Kamelet.model_validate(cast(object, yaml.safe_load(raw)))
    if item.metadata.labels["camel.apache.org/kamelet.type"] != "source":
        return None
    if (
        item.metadata.annotations["camel.apache.org/catalog.version"]
        != KAMELETS
    ):
        raise ValueError("Incompatible Kamelet version")
    schema = _Definition.model_validate(item.spec["definition"])
    return Entry(
        id=item.metadata.name,
        title=_display(schema.title),
        description=_display(schema.description),
        version=KAMELETS,
        parameters=_parameters(schema.properties, frozenset(schema.required)),
    )


def _read(
    path: Path,
    digest: str,
    prefix: str,
    suffix: str,
    parse: Callable[[bytes], Entry | None],
) -> list[Entry]:
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("Unexpected Apache archive digest")
        stream.seek(0)
        with ZipFile(stream) as jar:
            matches = (
                parse(jar.read(name))
                for name in jar.namelist()
                if name.startswith(prefix) and name.endswith(suffix)
            )
            return _index(matches)


def _index(matches: Iterable[Entry | None]) -> list[Entry]:
    entries: dict[str, Entry] = {}
    for entry in matches:
        if entry is None:
            continue
        if entry.id in entries:
            raise ValueError("Duplicate connector")
        entries[entry.id] = entry
    if not entries:
        raise ValueError("No matching schemas")
    return [entries[key] for key in sorted(entries)]


def project(catalog: Path, kamelets: Path) -> str:
    """Render stable, sorted JSON with one line per entry for diff review."""
    components = _read(
        catalog,
        CATALOG_SHA,
        "org/apache/camel/catalog/components/",
        ".json",
        component,
    )
    sources = _read(
        kamelets, KAMELETS_SHA, "kamelets/", ".kamelet.yaml", source
    )
    header = json.dumps(VERSION)
    return (
        f'{{"version":{header},"components":[\n'
        + ",\n".join(entry.model_dump_json() for entry in components)
        + '\n],"kamelets":[\n'
        + ",\n".join(entry.model_dump_json() for entry in sources)
        + "\n]}\n"
    )
