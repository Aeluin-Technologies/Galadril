"""Serve an integrity-checked catalogue of deployment-owned Agent Skills."""

from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path

import yaml
from galadril_mcp_core.provider import SkillSource, skill_files
from mcp import MCPError
from mcp.server.context import ServerRequestContext
from mcp.server.extension import Extension, MethodBinding, ResourceBinding
from mcp.server.mcpserver.resources import TextResource
from mcp.types import INVALID_PARAMS, PaginatedRequestParams, RequestParams
from pydantic import Field, JsonValue, TypeAdapter

WORKSPACE_SKILL = Path(__file__).with_name("galadril-latex")
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_MODERN = frozenset({"2026-07-28"})


def workspace_skill() -> SkillSource:
    """Use the same workspace files for MCP discovery and client packaging."""
    return SkillSource(
        WORKSPACE_SKILL.name, tuple(skill_files(WORKSPACE_SKILL))
    )


class SkillRead(RequestParams):
    uri: str = Field(min_length=1, max_length=1024)


class PackagedSkills(Extension):
    identifier = "io.modelcontextprotocol/skills"

    def __init__(self, skills: tuple[SkillSource, ...]) -> None:
        self._entries: dict[str, dict[str, JsonValue]] = {}
        self._resources: list[ResourceBinding] = []
        for folder in skills:
            prefix = f"skill://galadril/{folder.name}/"
            if prefix + "SKILL.md" in self._entries:
                raise ValueError("Duplicate packaged Skill")
            manifest: list[JsonValue] = []
            frontmatter: dict[str, JsonValue] = {}
            for relative, path in folder.resources:
                content = path.read_bytes()
                text = content.decode("utf-8")
                uri = prefix + relative
                description = None
                if relative == "SKILL.md":
                    _, start, remainder = text.partition("---\n")
                    metadata, end, _ = remainder.partition("\n---\n")
                    if not start or not end:
                        raise ValueError(
                            "Packaged Skill requires YAML frontmatter"
                        )
                    frontmatter = _JSON_OBJECT.validate_python(
                        yaml.safe_load(metadata)
                    )
                    description = frontmatter.get("description")
                    if (
                        frontmatter.get("name") != folder.name
                        or not isinstance(description, str)
                        or not description
                    ):
                        raise ValueError(
                            "Packaged Skill name or description is invalid"
                        )
                self._resources.append(
                    ResourceBinding(
                        TextResource(
                            uri=uri,
                            name=folder.name
                            if relative == "SKILL.md"
                            else f"{folder.name}/{relative}",
                            description=description,
                            mime_type="text/markdown"
                            if relative.endswith(".md")
                            else "application/yaml",
                            text=text,
                        )
                    )
                )
                manifest.append(
                    {
                        "uri": uri,
                        "digest": "sha256:" + sha256(content).hexdigest(),
                        "size": len(content),
                    }
                )
            uri = prefix + "SKILL.md"
            self._entries[uri] = {
                "uri": uri,
                "frontmatter": frontmatter,
                "resources": manifest,
            }

    def resources(self) -> Sequence[ResourceBinding]:
        return self._resources

    def methods(self) -> Sequence[MethodBinding]:
        return (
            MethodBinding(
                "skills/list", PaginatedRequestParams, self.list_skills, _MODERN
            ),
            MethodBinding("skills/get", SkillRead, self.get_skill, _MODERN),
        )

    async def list_skills(
        self,
        context: ServerRequestContext[None, object],
        params: PaginatedRequestParams,
    ) -> dict[str, JsonValue]:
        """The small bundled catalogue fits in a single response."""
        if params.cursor is not None:
            raise MCPError(code=INVALID_PARAMS, message="Unknown skills cursor")
        return {
            "resultType": "complete",
            "skills": list(self._entries.values()),
        }

    async def get_skill(
        self, context: ServerRequestContext[None, object], params: SkillRead
    ) -> dict[str, JsonValue]:
        if (skill := self._entries.get(params.uri)) is None:
            raise MCPError(code=INVALID_PARAMS, message="Unknown skill URI")
        return {"resultType": "complete", "skill": skill}
