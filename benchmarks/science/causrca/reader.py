"""Private causRCA source boundary. Only projected observations may leave."""

import csv
import hashlib
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO, TextIOWrapper
from pathlib import Path
from typing import Literal
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, Field

from science.causrca.channels import CHANNELS
from science.contracts import Observation
from science.files import regular_reader

_DIGEST = "bf4f9099c0a61d839cc7d550bbe592ca1cbd5bd4801d90b62926f131a98e5100"
_SCENARIOS = {
    "coolant": ("22", "27", "28", "35"),
    "hydraulics": ("8", "9", "10", "12", "13", "14", "15", "18", "20"),
    "probe": ("1", "2_3", "4", "5", "6", "7"),
}
_ALIASES = {node: f"x{i}" for i, node in enumerate(sorted(CHANNELS))}
_EMPTY = tuple((name, "") for name in _ALIASES.values())


@dataclass(frozen=True, slots=True)
class Recording:
    """Private partition key for an entire log, including all tied timestamps."""

    selection: str
    system: str
    scenario: str
    run: int
    split: Literal["train", "validation", "test"]


class _Decision(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="ignore", hide_input_in_errors=True
    )
    diagnosis_at: float = Field(ge=0, allow_inf_nan=False)


def alias(node: str) -> str:
    """Encode an observed OPC UA signal without consulting causal annotations."""
    return _ALIASES[node]


def recording(selection: str) -> Recording:
    """Accept only observation files and group fault runs by scenario."""
    real = re.fullmatch(r"real_op/dataset_real_op_([0-9]{5})\.csv", selection)
    if real:
        group = int(real[1]) % 10
        return Recording(
            selection,
            "real_op",
            real[1],
            0,
            "train" if group < 8 else "validation" if group == 8 else "test",
        )
    match = re.fullmatch(
        r"dig_twin/exp_(coolant|hydraulics|probe)/exp_([0-9]+)(_3)?/run_([1-9])/faultDataset_\1_exp\2_run_\4\.csv",
        selection,
    )
    if not match:
        raise ValueError("Invalid digital twin recording")
    system = match[1]
    scenario = match[2] + (match[3] or "")
    scenarios = _SCENARIOS[system]
    if scenario not in scenarios:
        raise ValueError("Unknown fault scenario")
    return Recording(
        selection,
        system,
        scenario,
        int(match[4]),
        "test"
        if scenario == scenarios[-1]
        else "validation"
        if scenario == scenarios[-2]
        else "train",
    )


def verified_archive(source: Path) -> ZipFile:
    """Open verified private archive bytes for preparation or scoring only."""
    with regular_reader(source) as stream:
        data = stream.read(3616851)
    if hashlib.sha256(data).hexdigest() != _DIGEST:
        raise ValueError("Unexpected causRCA archive")
    return ZipFile(BytesIO(data))


def recordings(source: Path) -> tuple[Recording, ...]:
    """Inventory the exact Zenodo release, excluding graphs and annotations."""
    with verified_archive(source) as archive:
        return tuple(
            recording(name)
            for name in sorted(archive.namelist())
            if name.endswith(".csv")
            and (name.startswith("real_op/") or "/run_" in name)
        )


def _event(node: str, value: str, kind: str) -> tuple[tuple[str, str], ...]:
    if not value or CHANNELS.get(node) != kind:
        raise ValueError("Invalid channel")
    if kind in {"Alarm", "Binary"} and value not in {"True", "False"}:
        raise ValueError("Invalid boolean")
    if kind in {"Continuous", "Counter"} and not re.fullmatch(
        r"-?\d+(?:\.\d+)?", value
    ):
        raise ValueError("Invalid number")
    name = alias(node)
    i = int(name[1:])
    return _EMPTY[:i] + ((name, value),) + _EMPTY[i + 1 :]


def seconds(text: str) -> Decimal:
    """Parse nonnegative decimal OPC UA publication seconds."""
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,3})?", text):
        raise ValueError("Invalid publication time")
    return Decimal(text)


def changes(
    stream: BytesIO,
    cut: Decimal | None = None,
    *,
    wire_names: Mapping[str, str] | None = None,
) -> Iterator[Observation]:
    """Preserve all ties and validate decoded names against the same schema.

    With a wire vocabulary, every input name must be an explicit member.
    Raw names cannot pass through an anonymous projection.
    """
    with TextIOWrapper(stream, encoding="utf-8", newline="") as text:
        rows = csv.reader(text, strict=True)
        if next(rows, None) != ["time_s", "node", "value", "type"]:
            raise ValueError("Incorrect OPC UA schema")
        previous = Decimal(0)
        for index, (timestamp, node, value, kind) in enumerate(rows):
            instant = seconds(timestamp)
            if instant < previous:
                raise ValueError("Out-of-order update")
            if cut is not None and instant > cut:
                return
            if wire_names is not None:
                node = wire_names.get(node, "")
            yield Observation(index, timestamp, _event(node, value, kind))
            previous = instant


def observations(source: Path, selection: str) -> Iterator[Observation]:
    """Project one whole recording for replay or structural discovery."""
    selected = recording(selection)
    with verified_archive(source) as archive:
        yield from changes(BytesIO(archive.read(selected.selection)))


def diagnostic_observations(
    source: Path, selection: str
) -> Iterator[Observation]:
    """Stop at the inclusive published decision time for fault ranking."""
    _, events = diagnostic_window(source, selection)
    yield from events


def diagnostic_window(
    source: Path, selection: str
) -> tuple[Decimal, Iterator[Observation]]:
    """Return the private decision time and corresponding observation prefix."""
    if recording(selection).system == "real_op":
        raise ValueError("No annotated diagnosis")
    with verified_archive(source) as archive:
        metadata = archive.read(selection.rsplit("/", 1)[0] + "/causes.json")
        decision = _Decision.model_validate_json(metadata)
        cutoff = Decimal(str(decision.diagnosis_at))
        return cutoff, changes(BytesIO(archive.read(selection)), cutoff)
