"""Operator-approved installation schemas for tenant configuration."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Literal

from galadril_pipeline.capabilities import CapabilityId
from pydantic import (
    AfterValidator,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

from galadril_plugin_sdk.frontend import (
    PresentationContract,
    reserved_identifier,
    validate_plain_text,
)

_INPUT_ID = re.compile(r"[a-z][a-z0-9_]{0,47}")
_SECRET_WORDS = frozenset(
    {
        "api_key",
        "apikey",
        "credential",
        "oauth",
        "passphrase",
        "passwd",
        "password",
        "private_key",
        "privatekey",
        "secret",
        "token",
    }
)
_MAX_INTEGER = 1_000_000


def _input_id(value: str) -> str:
    if (
        _INPUT_ID.fullmatch(value) is None
        or reserved_identifier(value)
        or any(word in value for word in _SECRET_WORDS)
    ):
        raise ValueError("Invalid or reserved installation input identifier")
    return value


def _short_text(value: str) -> str:
    return validate_plain_text(value, 128)


def _option_text(value: str) -> str:
    return validate_plain_text(value, 64)


def _output_text(value: str) -> str:
    return validate_plain_text(value, 256)


type InstallationInputId = Annotated[str, AfterValidator(_input_id)]
type InstallationLabel = Annotated[str, AfterValidator(_short_text)]
type InstallationOption = Annotated[str, AfterValidator(_option_text)]
type InstallationOutput = Annotated[str, AfterValidator(_output_text)]
type InstallationVersion = Annotated[
    str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9.+_-]+$")
]
type InstallationValue = str | int | bool
type InstallationParameters = dict[str, InstallationValue]


class _Input(PresentationContract):
    id: InstallationInputId
    label: InstallationLabel
    required: StrictBool


class InstallationInteger(_Input):
    """An integer within operator-approved bounds."""

    type: Literal["integer"]
    min: StrictInt = Field(ge=-_MAX_INTEGER, le=_MAX_INTEGER)
    max: StrictInt = Field(ge=-_MAX_INTEGER, le=_MAX_INTEGER)

    @model_validator(mode="after")
    def validate_bounds(self) -> InstallationInteger:
        """Reject contradictory numeric bounds."""
        if self.min > self.max:
            raise ValueError("Invalid installation integer range")
        return self


class InstallationSelect(_Input):
    """One of two or more explicitly listed plain-text options."""

    type: Literal["select"]
    options: tuple[InstallationOption, ...] = Field(min_length=2, max_length=16)

    @model_validator(mode="after")
    def validate_options(self) -> InstallationSelect:
        """Keep choice labels and submitted values unambiguous."""
        if len(set(self.options)) != len(self.options):
            raise ValueError("Repeated installation option")
        return self


class InstallationBoolean(_Input):
    """A tenant choice expressed as a JSON boolean."""

    type: Literal["boolean"]


class InstallationText(_Input):
    """A plain-text tenant choice, bounded to 128 UTF-8 bytes."""

    type: Literal["text"]


type InstallationInput = Annotated[
    InstallationInteger
    | InstallationSelect
    | InstallationBoolean
    | InstallationText,
    Field(discriminator="type"),
]


class InstallationDependency(PresentationContract):
    """An exact release the tenant must activate before this release."""

    capability_id: CapabilityId = Field(alias="capabilityId")
    version: InstallationVersion


class MarketplaceInstallation(PresentationContract):
    """A closed installation contract attached to marketplace approval."""

    version: Literal[1]
    inputs: tuple[InstallationInput, ...] = Field(max_length=16)
    dependencies: tuple[InstallationDependency, ...] = Field(max_length=16)
    outputs: tuple[InstallationOutput, ...] = Field(max_length=16)

    @field_validator("version", mode="before")
    @classmethod
    def validate_version(cls, version: object) -> object:
        """Reject booleans and floating-point versions at the wire boundary."""
        if type(version) is not int:
            raise ValueError("Invalid installation contract version")
        return version

    @model_validator(mode="after")
    def validate_contract(self) -> MarketplaceInstallation:
        """Resolve local identifiers without activating any dependency."""
        if not (self.inputs or self.dependencies or self.outputs):
            raise ValueError("Empty installation contract")
        if len({item.id for item in self.inputs}) != len(self.inputs):
            raise ValueError("Repeated installation input identifier")
        if len({item.capability_id for item in self.dependencies}) != len(
            self.dependencies
        ):
            raise ValueError("Repeated installation dependency")
        return self

    def validate_parameters(
        self, values: Mapping[str, object]
    ) -> InstallationParameters:
        """Validate all required and supplied values against this contract.

        Raises:
            ValueError: A value is unknown, missing, or invalid.
        """
        declared = {item.id: item for item in self.inputs}
        if values.keys() - declared.keys() or any(
            item.required and item.id not in values for item in self.inputs
        ):
            raise ValueError("Missing or unknown installation input")
        return {
            identifier: _validate_parameter(declared[identifier], value)
            for identifier, value in values.items()
        }


def _validate_parameter(
    specification: InstallationInput, value: object
) -> InstallationValue:
    if isinstance(specification, InstallationBoolean):
        if isinstance(value, bool):
            return value
    elif isinstance(specification, InstallationInteger):
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and specification.min <= value <= specification.max
        ):
            return value
    elif isinstance(specification, InstallationSelect):
        if isinstance(value, str) and value in specification.options:
            return value
    elif isinstance(value, str):
        return _short_text(value)
    raise ValueError("Invalid installation input value")
