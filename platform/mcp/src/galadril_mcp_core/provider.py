"""Typed contributions to a host-authenticated MCP namespace."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib.resources.abc import Traversable

import httpx
from mcp.server.mcpserver import MCPServer


@dataclass(frozen=True, slots=True)
class SkillSource:
    """A packaged Skill and its relative files, including its frontmatter."""

    name: str
    resources: tuple[tuple[str, Traversable], ...]


@dataclass(frozen=True, slots=True)
class Provider:
    """The host supplies authentication, transport and the shared HTTP client."""

    register: Callable[[MCPServer[None], httpx.AsyncClient], None]
    instructions: str
    skills: tuple[SkillSource, ...]
    scopes: tuple[str, ...]


def skill_files(folder: Traversable) -> Iterator[tuple[str, Traversable]]:
    yield "SKILL.md", folder.joinpath("SKILL.md")
    for directory in ("agents", "references"):
        subtree = folder.joinpath(directory)
        if subtree.is_dir():
            for path in sorted(subtree.iterdir(), key=lambda item: item.name):
                if path.is_file() and path.name.endswith((".md", ".yaml")):
                    yield f"{directory}/{path.name}", path
