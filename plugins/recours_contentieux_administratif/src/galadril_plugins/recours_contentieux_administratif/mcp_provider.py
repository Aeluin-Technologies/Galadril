"""Legal MCP tools and their packaged research procedures."""

from collections.abc import Iterator
from functools import partial
from importlib.resources import files
from importlib.resources.abc import Traversable

from galadril_mcp_core.provider import Provider, SkillSource, skill_files
from galadril_plugins.recours_contentieux_administratif.research import piste

_LEGAL_METHODS = ("recherche-jurisprudence", "recherche-normes")

LEGAL_WORKFLOW = (
    "Use the recherche-jurisprudence and recherche-normes skills. Send only "
    "public legal terms. Run search_decisions with opposing solution filters "
    "and read full decisions and appeals with get_decision. Resolve dated norms "
    "with search_norms and get_norm. Use search and fetch for official sources "
    "and verify_citation to confirm each French citation against Légifrance."
)


def legal_root() -> Traversable:
    return files("galadril_plugins.recours_contentieux_administratif").joinpath(
        "skills/librejustice"
    )


def _resources(folder: Traversable) -> Iterator[tuple[str, Traversable]]:
    yield from skill_files(folder)
    if folder.name == "galadril-legal-research":
        for name in ("LICENSE.md", "README.md"):
            yield f"references/librejustice/{name}", legal_root().joinpath(name)
        # Keep the provider references relative to their original procedure.
        for name in _LEGAL_METHODS:
            for relative, path in skill_files(legal_root().joinpath(name)):
                if relative.endswith(".md"):
                    filename = (
                        "procedure.md" if relative == "SKILL.md" else relative
                    )
                    yield f"references/{name}/{filename}", path


def research_skills() -> tuple[SkillSource, ...]:
    """Bundle all legal method references under the original procedure."""
    folders = (
        files("galadril_plugins.recours_contentieux_administratif").joinpath(
            "skills/galadril-legal-research"
        ),
        *(legal_root().joinpath(name) for name in _LEGAL_METHODS),
    )
    return tuple(
        SkillSource(folder.name, tuple(_resources(folder)))
        for folder in folders
    )


def provider(*, workspace: bool) -> Provider:
    """Bind the required OAuth scopes to this deployment's composition."""
    return Provider(
        register=partial(piste.register, unified=workspace),
        instructions=LEGAL_WORKFLOW,
        skills=research_skills(),
        scopes=("legal:read",),
    )
