"""Store MCP provider credentials outside generated Compose configuration."""

from __future__ import annotations

import getpass
import stat
import warnings
from os import stat_result
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rich.console import Console
from rich.prompt import Confirm, Prompt

from .files import BootstrapError, read, write

Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
Label = Annotated[str, Field(pattern=r"^[a-zA-Z0-9 _-]{1,90}$")]
FieldName = Annotated[str, Field(pattern=r"^([A-Z][A-Z0-9_]{0,62})?$")]


class Credential(BaseModel):
    """Describe operator input fields without containing any secret values."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    filename: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}-key$")
    variable: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,90}_FILE$")
    target: str = Field(pattern=r"^/run/secrets/[a-z][a-z0-9-]{0,62}$")
    fields: tuple[tuple[FieldName, Label], ...] = Field(
        min_length=1, max_length=8
    )


class Selection(BaseModel):
    """Only private, operator-selected Compose files may extend local services."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1]
    compose: tuple[
        Annotated[
            str, Field(pattern=r"^extension-[a-z][a-z0-9-]{0,62}\.yaml$")
        ],
        ...,
    ] = Field(min_length=1, max_length=16)
    credentials: dict[Name, Credential] = Field(max_length=32)


def selection(directory: Path) -> Selection | None:
    """Load only local operator state. Installed packages cannot opt themselves in."""
    path = directory / "extensions.json"
    if not path.exists() and not path.is_symlink():
        return None
    if directory.is_symlink() or private_file(path) is None:
        raise BootstrapError("Expected private extension settings")
    try:
        settings = Selection.model_validate_json(read(path), strict=True)
    except ValidationError:
        raise BootstrapError("Invalid extension settings") from None
    specs = tuple(settings.credentials.values())
    if (
        "done" in settings.credentials
        or len(set(settings.compose)) != len(settings.compose)
        or len({item.variable for item in specs}) != len(specs)
        or len({item.filename for item in specs}) != len(specs)
        or len({item.target for item in specs}) != len(specs)
        or any(
            private_file(directory / name) is None for name in settings.compose
        )
    ):
        raise BootstrapError("Missing or ambiguous extension settings")
    return settings


def configured_credentials(directory: Path) -> dict[str, Credential]:
    """Resolve the menu and the mounts from the same operator selection."""
    settings = selection(directory)
    return settings.credentials if settings else {}


def compose_overlays(directory: Path) -> tuple[str, ...]:
    """Return Compose file arguments in explicit operator order."""
    settings = selection(directory)
    if settings is None:
        return ()
    return tuple(
        value
        for name in settings.compose
        for value in ("-f", str(directory / name))
    )


def private_file(path: Path) -> stat_result | None:
    """Inspect the mount source without following links or reading key material."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        return None
    return info


def _read_fields(fields: tuple[tuple[str, str], ...]) -> bytes | None:
    """Abort before writing when an entry is incomplete or cannot be masked."""
    lines: list[str] = []
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        for name, label in fields:
            try:
                value = getpass.getpass(f"{label} (hidden, blank cancels): ")
            except (getpass.GetPassWarning, EOFError):
                raise BootstrapError(
                    "A private terminal is required for credential entry"
                ) from None
            if not value:
                return None
            if len(value) > 2048 or any(
                not "!" <= char <= "~" for char in value
            ):
                raise BootstrapError(
                    "Credential must be a single printable token"
                )
            lines.append(f"{name}={value}" if name else value)
    return ("\n".join(lines) + "\n").encode()


def configure(directory: Path, console: Console) -> None:
    """Let the operator add only the provider credentials available to them."""
    credentials = configured_credentials(directory)
    if not credentials:
        console.print("No local MCP providers configured.")
        return
    for name, credential in credentials.items():
        status = (
            "configured"
            if private_file(directory / credential.filename)
            else "unconfigured"
        )
        console.print(f"{name}: {status}")
    while (
        choice := Prompt.ask(
            "MCP credential",
            choices=[*credentials, "done"],
            default="done",
            console=console,
        )
    ) != "done":
        credential = credentials[choice]
        destination = directory / credential.filename
        if destination.is_symlink():
            raise BootstrapError("Refusing a symlinked credential file")
        if destination.exists() and not Confirm.ask(
            "Replace the existing credential?", default=False, console=console
        ):
            continue
        if (data := _read_fields(credential.fields)) is not None:
            write(destination, data)
            console.print(f"Saved {choice} credentials.")
