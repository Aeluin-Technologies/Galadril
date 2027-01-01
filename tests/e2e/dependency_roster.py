"""Verify the mapping of authorized fixture events to state instances."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from clients import ONTOLOGY_ID, TENANT_ID

_PATH = re.compile(
    r"s3://lake/"
    + re.escape(TENANT_ID)
    + r"/raw/default/[A-Za-z0-9_-]+/e2e-record-([0-9]{2})\.txt"
)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Invalid fixture metadata")
    return value


def state_key(instance: str) -> str:
    """Bind the physical instance to this fixture tenant and GOL symbol."""
    fields = TENANT_ID, ONTOLOGY_ID, "ObservationState", instance
    return "-".join(item.encode().hex() for item in fields)


@dataclass(frozen=True, slots=True)
class StudyInputs:
    """Distinct historical resources, never an authorization."""

    contributor: str
    untouched: str
    control: str
    resources: frozenset[str]

    @classmethod
    def bind(
        cls, rows: Sequence[tuple[object, ...]], command: str, entity: str
    ) -> "StudyInputs":
        """Resolve the selected and control inputs against the source roster.

        Raises:
            ValueError: If the source, state or cohort is ambiguous.
        """
        if len(rows) != 36:
            raise ValueError("Incomplete source roster")
        states: dict[int, str] = {}
        events: set[str] = set()
        others: set[str] = set()
        for row in rows:
            path, label, owner, event, symbol, instance = map(_text, row)
            match = _PATH.fullmatch(path)
            if match is None or symbol != f"{ONTOLOGY_ID}::ObservationState":
                raise ValueError("Foreign source or state")
            index = int(match[1])
            if index == 0 and command != "raw:" + path.removeprefix(
                "s3://lake/"
            ):
                raise ValueError("Dispatch source changed")
            if index < 30:
                if label != "alpha" or owner != entity:
                    raise ValueError("Unexpected subject")
            else:
                if label != "decoy" or owner == entity:
                    raise ValueError("Unexpected control")
                others.add(owner)
            events.add(event)
            states[index] = state_key(instance)
        keys = frozenset(states.values())
        if (
            set(states) != set(range(36))
            or len(events) != 36
            or len(keys) != 36
            or len(others) != 1
        ):
            raise ValueError("Ambiguous observation roster")
        return cls(states[15], states[16], states[33], keys)
