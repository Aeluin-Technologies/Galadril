"""Fixed engineering hypotheses for a single wind manipulator at a time."""

from typing import Final

from amarth.knowledge.records import parse
from science.causal_memory.delivery import read_flat, read_journal

SENSORS: Final[tuple[str, ...]] = (
    "current_in",
    "current_out",
    "rpm_in",
    "rpm_out",
    "pressure_upwind",
    "pressure_downwind",
    "pressure_ambient",
    "pressure_intake",
    "mic",
    "signal_1",
    "signal_2",
)
_PRESSURES = SENSORS[4:8]
_TARGETS: Final[dict[str, tuple[str, ...]]] = {
    **{
        f"{kind}_{number}": (f"signal_{number}",)
        for kind in ("osr", "v", "pot")
        for number in (1, 2)
    },
    "osr_mic": ("mic",),
    "v_mic": ("mic",),
    **{name.replace("pressure_", "osr_"): (name,) for name in _PRESSURES},
    **{
        f"{kind}_{side}": (f"current_{side}",)
        for kind in ("v", "osr")
        for side in ("in", "out")
    },
    "res_in": ("rpm_in",),
    "res_out": ("rpm_out",),
    "load_in": ("current_in", "rpm_in"),
    "load_out": ("current_out", "rpm_out"),
    "hatch": _PRESSURES,
}


def advice(source: str) -> tuple[int, ...]:
    """Return zero-based candidate indices in canonical sensor order.

    The relative cut contains only this manipulator's design hypotheses.
    Agreement of the readers verifies delivery, not a measured effect.

    Raises:
        ValueError: Unknown manipulator or modified candidate history.
        PermissionError: A reader refused the release.
        RuntimeError: The journal peer failed.
    """
    targets = _TARGETS.get(source)
    if targets is None:
        raise ValueError("Unknown wind manipulator")
    rows = "".join(
        f"1\tc{i}\tput\tcandidate\t{source}\t{name}\twind\tpos\t1\t2\tdesign\n"
        for i, name in enumerate(targets)
    ).encode("ascii")
    frame = b"1\t1\tnone\n" + rows
    flat = read_flat(frame)
    journal = read_journal(frame)
    if flat != rows or journal != rows:
        raise ValueError("Wind candidate history mismatch")
    return tuple(SENSORS.index(row.object) for row in parse(journal))
