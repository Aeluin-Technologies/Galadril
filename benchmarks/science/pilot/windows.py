"""Frozen scientific slices. No selection uses fault labels or graph outcomes."""

from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from typing import Literal

from science import causrca, causrca_eval
from science.contracts import Observation
from science.files import regular_reader
from science.pilot.design import Trial, future
from science.river_eval import Series

PANELS = {
    "coolant": ("x14", "x34", "x37", "x78", "x79"),
    "hydraulics": ("x31", "x72", "x73", "x74"),
    "probe": tuple(f"x{i}" for i in range(42, 51)),
}
RANKING_EXTRAS = {
    "coolant": ("x5", "x7", "x11", "x13", "x33", "x36"),
    "hydraulics": ("x22", "x23", "x24", "x26", "x27", "x28", "x29", "x30"),
    "probe": (),
}
RIVERS = (
    "east:confounder_3:0",
    "east:random_3:0",
    "flood:confounder_3:0",
    "flood:random_3:0",
    "east:random_3:68",
)
PINS = Path(__file__).resolve().parents[1] / "river_eval/smoke.sha256"


def _training(source: Path, names: tuple[str, ...]) -> tuple[Observation, ...]:
    raw = causrca.observations(source, "real_op/dataset_real_op_31410.csv")
    samples = tuple(causrca.regularize(raw, names, 250))
    if len(samples) < 1024:
        raise ValueError("Incomplete healthy reference")
    return samples[:1024]


def machinery(
    source: Path, mode: Literal["discovery", "autonomous", "expert"]
) -> Iterator[Trial]:
    """One discovery fit per panel, diagnosis on complete held-out scenarios."""
    for key, panel in PANELS.items():
        names = panel if mode == "discovery" else panel + RANKING_EXTRAS[key]
        training = _training(source, names)
        if mode == "discovery":
            yield Trial(key, mode, training)
            continue
        graph = ()
        if mode == "expert":
            graph = tuple(
                e
                for e in causrca_eval.expert_edges(source, "full")
                if e.source in names and e.target in names
            )
        for record in causrca.recordings(source):
            if record.system != key or record.split != "test":
                continue
            cutoff, events = causrca.diagnostic_window(source, record.selection)
            try:
                incident = tuple(
                    causrca.regularize(events, names, 250, cutoff=cutoff)
                )[-80:]
            except ValueError as exc:
                if str(exc) != "Missing signal":
                    raise
                incident = ()
            yield Trial(
                record.selection,
                mode,
                training,
                incident,
                graph,
                unavailable=len(incident) < 80,
            )


def _series(directory: Path, ordinal: int, raw: bool) -> Series:
    stem = "window" if raw else "preprocess"
    name = f"{stem}-{ordinal}.json"
    pins = dict(
        (key, checksum)
        for checksum, key in map(str.split, PINS.read_text().splitlines())
    )
    path = directory / name
    with regular_reader(path) as stream:
        data = stream.read(1_048_577)
    if sha256(data).hexdigest() != pins[f"./{name}"]:
        raise ValueError("Unexpected prepared series")
    return Series.model_validate_json(data)


def _rows(series: Series) -> tuple[Observation, ...]:
    return tuple(
        Observation(
            i,
            t,
            tuple(
                (f"x{j}", str(value) if value is not None else "")
                for j, value in enumerate(cells)
            ),
        )
        for i, (t, cells) in enumerate(
            zip(series.timestamps, series.values, strict=True)
        )
    )


def catchments(directory: Path, raw: bool) -> Iterator[Trial]:
    """Evaluate every frozen graph, retaining the entirely missing station case."""
    for i, key in enumerate(RIVERS):
        if i == 0:
            unavailable = _series(directory, 0, True)
            if not any(
                all(row[index] is None for row in unavailable.values)
                for index in range(len(unavailable.values[0]))
            ):
                raise ValueError("Missingness counterexample changed")
            yield Trial(
                key, "forecast" if raw else "discovery", (), unavailable=True
            )
            continue
        rows = _rows(_series(directory, i, raw))
        if raw:
            yield from future(key, rows)
        else:
            # Official normalization and interpolation use the whole input.
            # Refit them separately before exposing a shorter window.
            from science.river_eval import preprocess

            full = _series(directory, i, True)
            for n in (1536, 3072):
                if n < len(full.values):
                    prefix = Series(
                        timestamps=full.timestamps[:n], values=full.values[:n]
                    )
                    yield Trial(
                        key,
                        "discovery",
                        _rows(preprocess(directory.parent / "model", prefix)),
                    )
            yield Trial(key, "discovery", rows)
