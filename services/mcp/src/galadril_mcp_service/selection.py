"""Validate the operator's bounded list of installed MCP providers."""

import re
from dataclasses import dataclass

_REFERENCE = re.compile(r"([a-z][a-z0-9_.-]{1,127})@([A-Za-z0-9._+-]{1,64})")

type Selection = str | tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Composition:
    """One audience with at most one version of each capability."""

    workspace: bool
    plugins: tuple[tuple[str, str], ...]

    @classmethod
    def parse(cls, selection: Selection) -> "Composition":
        """Preserve the deployed single-pin syntax, including version build suffixes."""
        if isinstance(selection, str):
            names = (
                ("workspace", selection.removeprefix("workspace+"))
                if selection.startswith("workspace+")
                else (selection,)
            )
        else:
            names = selection
        if not 1 <= len(names) <= 16:
            raise ValueError("Invalid MCP provider count")
        workspace = names[0] == "workspace"
        pins: dict[str, str] = {}
        for reference in names[1:] if workspace else names:
            match = _REFERENCE.fullmatch(reference)
            if not match or match[1] in pins or match[1] == "workspace":
                raise ValueError("Invalid or duplicate installed MCP provider")
            pins[match[1]] = match[2]
        return cls(workspace, tuple(pins.items()))

    @property
    def combined(self) -> bool:
        """A delegated grant for one capability cannot authorize a shared catalogue."""
        return len(self.plugins) + int(self.workspace) > 1
