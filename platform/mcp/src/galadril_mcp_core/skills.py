"""Read the shared workspace skill without starting an MCP server."""

from collections.abc import Iterator
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable


@dataclass(frozen=True, slots=True)
class SkillSource:
    """A packaged Skill and its relative files, including its frontmatter."""

    name: str
    resources: tuple[tuple[str, Traversable], ...]


def skill_files(folder: Traversable) -> Iterator[tuple[str, Traversable]]:
    """Enumerate public skill files in deterministic package order."""
    yield "SKILL.md", folder.joinpath("SKILL.md")
    for directory in ("agents", "references"):
        subtree = folder.joinpath(directory)
        if subtree.is_dir():
            for path in sorted(subtree.iterdir(), key=lambda item: item.name):
                if path.is_file() and path.name.endswith((".md", ".yaml")):
                    yield f"{directory}/{path.name}", path


def workspace_skill() -> SkillSource:
    """Share identical LaTeX guidance between MCP and standalone clients."""
    root = files("galadril_mcp_core").joinpath("galadril-latex")
    return SkillSource(root.name, tuple(skill_files(root)))
