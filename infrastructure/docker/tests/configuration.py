"""Typed readers for Docker and Kubernetes deployment contract fixtures."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import yaml
from pydantic import ConfigDict, TypeAdapter

_STRICT = ConfigDict(strict=True, hide_input_in_errors=True)
_MAPPING = TypeAdapter(dict[str, object], config=_STRICT)
_RECORDS = TypeAdapter(list[dict[str, object]], config=_STRICT)
_SEQUENCE = TypeAdapter(list[object], config=_STRICT)
_STRINGS = TypeAdapter(list[str], config=_STRICT)
_TEXT = TypeAdapter(str, config=_STRICT)
_SERVICES = TypeAdapter(dict[str, dict[str, object]], config=_STRICT)


def mapping(value: object) -> dict[str, object]:
    """Validate a deployment record with string field names."""
    return _MAPPING.validate_python(value)


def records(value: object) -> list[dict[str, object]]:
    """Validate a list of deployment records."""
    return _RECORDS.validate_python(value)


def sequence(value: object) -> list[object]:
    """Validate a deployment list that permits multiple record shapes."""
    return _SEQUENCE.validate_python(value)


def strings(value: object) -> list[str]:
    """Validate an argument or short-syntax field sequence."""
    return _STRINGS.validate_python(value)


def text(value: object) -> str:
    """Validate a text field without coercing numbers or booleans."""
    return _TEXT.validate_python(value)


def load_yaml(path: Path) -> dict[str, object]:
    """Load one YAML record from a checked-in deployment fixture."""
    value = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    return mapping(value)


def load_yaml_documents(path: Path) -> list[dict[str, object]]:
    """Load an ordered list of YAML deployment records from a manifest."""
    source = path.read_text(encoding="utf-8")
    return records(cast(object, list(yaml.safe_load_all(source))))


def load_json(path: Path) -> dict[str, object]:
    """Load one JSON record from a checked-in deployment fixture."""
    return _MAPPING.validate_json(path.read_bytes())


def compose_services(source: str) -> dict[str, dict[str, object]]:
    """Read the rendered Compose service map without coercing its fields."""
    deployment = _MAPPING.validate_json(source)
    return _SERVICES.validate_python(deployment["services"])
