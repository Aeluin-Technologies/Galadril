"""Read bounded, authorized evidence from the public GOL SDK."""

from collections.abc import Awaitable
from typing import Protocol

from galadril_plugin_sdk.instances import (
    Instance,
    InstanceContext,
    InstanceSearch,
)
from galadril_plugins.recours_contentieux_administratif.litigation.correspondence import (
    Source,
)


class PleadingRecords(Protocol):
    """The owner session supplies exact entity lookups and authorized relations."""

    def get(self, instance_id: str) -> Awaitable[Instance]: ...

    def search(
        self, query: InstanceSearch
    ) -> Awaitable[tuple[Instance, ...]]: ...


def one[T](items: tuple[T, ...]) -> T:
    """Reject implicit choices from incomplete or ambiguous evidence."""
    if len(items) != 1:
        raise ValueError("Missing or ambiguous pleading source")
    return items[0]


def role(row: Instance, name: str) -> str:
    """Resolve a mandatory single relation endpoint."""
    return one(row.body.roles.get(name, ()))


def text(row: Instance, key: str, *, optional: bool = False) -> str:
    """Restrict headings and locators to single lines without control characters."""
    value = row.body.fields.get(key)
    if optional and value is None:
        return ""
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode()) > 32768
    ):
        raise ValueError("Invalid pleading field")
    clean = value.replace("\n", "") if key in {"body", "relief"} else value
    if not clean.replace("\u00a0", " ").replace("\u202f", " ").isprintable():
        raise ValueError("Invalid control in pleading")
    return value


class Evidence:
    """One review of up to 64 sources, scoped to one owner and deployment.

    Context responses can omit edges. Search each relation by its endpoint
    and reject a saturated page instead of silently truncating the filing.
    """

    def __init__(self, store: PleadingRecords) -> None:
        self.store = store
        self._selected: dict[str, Instance] = {}

    def _select(
        self, row: Instance, symbol: str, *, relation: bool
    ) -> Instance:
        pin = row.definition
        if (
            row.state != "active"
            or pin.ontology_id != "law.socle"
            or pin.module_version != "0.6.0"
            or pin.symbol != symbol
            or pin.kind != ("relation" if relation else "entity")
            or self._selected.setdefault(row.instance_id, row) != row
            or len(self._selected) > 64
        ):
            raise ValueError("Invalid or changed pleading source")
        return row

    async def entity(self, identifier: str, symbol: str) -> Instance:
        """Resolve a single entity without retrieving its entire neighborhood."""
        current = self._selected.get(identifier) or await self.store.get(
            identifier
        )
        if current.instance_id != identifier:
            raise ValueError("Mismatched pleading source")
        return self._select(current, symbol, relation=False)

    async def links(self, symbol: str, **roles: str) -> tuple[Instance, ...]:
        """Match every supplied role, starting with the narrowest endpoint."""
        endpoint = next(iter(roles.values()))
        results = await self.store.search(
            InstanceSearch(symbol=symbol, related_to=endpoint, limit=64)
        )
        if len(results) >= 64:
            raise ValueError("Too many pleading relations")
        for row in results:
            if any(
                identifier not in row.body.roles.get(key, ())
                for key, identifier in roles.items()
            ):
                raise ValueError("Conflicting filing relation")
        return tuple(
            self._select(row, symbol, relation=True)
            for row in sorted(results, key=lambda match: match.instance_id)
        )

    async def targets(
        self, symbol: str, entity: str, **roles: str
    ) -> tuple[Instance, ...]:
        """Resolve all unique targets in a stable order independent of row order."""
        links = await self.links(symbol, **roles)
        ids = [
            target
            for link in links
            for target in link.body.roles.get("target", ())
        ]
        if len(ids) != len(set(ids)) or len(ids) > 64:
            raise ValueError("Ambiguous or oversized target set")
        return tuple([await self.entity(key, entity) for key in sorted(ids)])

    def sources(self) -> tuple[Source, ...]:
        """Use SDK scope validation to reject cross-owner or mixed-publication joins."""
        context = InstanceContext(
            version=1,
            instances=tuple(
                self._selected[key] for key in sorted(self._selected)
            ),
        )
        return tuple(
            Source(
                row.instance_id,
                row.revision,
                row.definition,
                row.body.documents,
            )
            for row in context.instances
        )
