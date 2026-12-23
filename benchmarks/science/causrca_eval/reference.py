"""Load evaluator-only artifacts from the locked Zenodo archive."""

import csv
from io import StringIO
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict, Field

from science.causrca import alias, verified_archive
from science.causrca.reader import recording
from science.contracts import Edge


class _Description(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    manipulatedVars: tuple[str, ...] = Field(min_length=1)


def truth(source: Path, selection: str) -> tuple[str, ...]:
    """Recover manipulated variables only after prediction is frozen."""
    if recording(selection).system == "real_op":
        raise ValueError("No annotated fault in operational data")
    experiment = PurePosixPath(selection).parent.parent
    with verified_archive(source) as archive:
        archive.getinfo(selection)
        data = archive.read(f"{experiment}/{experiment.name}_description.json")
    return tuple(
        alias(node)
        for node in _Description.model_validate_json(data).manipulatedVars
    )


def expert_edges(source: Path, system: str) -> tuple[Edge, ...]:
    """Read the directed reference. Zero lag denotes an unlagged graph."""
    if system == "full":
        member = "expert_graph/all_edges.csv"
    elif system in {"coolant", "hydraulics", "probe"}:
        member = f"dig_twin/exp_{system}/{system}_edges.csv"
    else:
        raise ValueError("Unknown reference graph")
    with verified_archive(source) as archive:
        text = archive.read(member).decode("utf-8")
    return tuple(
        Edge(alias(row["source_label"]), alias(row["target_label"]), 0)
        for row in csv.DictReader(StringIO(text), strict=True)
    )
