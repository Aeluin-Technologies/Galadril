"""Visible records for a synthetic split-register decision."""

from dataclasses import dataclass

type Codes = tuple[int, int, int]
type Baseline = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class Pair:
    """One opaque comparison, with the receipt in its original field order."""

    alias: str
    intake: Codes
    receipt: tuple[int, int, int, int]


type Row = tuple[Pair, Pair, Pair]


@dataclass(frozen=True, slots=True)
class Panel:
    """Two alternative 01/02/12 rosters and aligned index observations.

    Layout zero places birth before issue. Layout one reverses them.
    Audits count historical birth errors. Keep responses and intact P,Q,M,R
    controls outside linkage. Only one source can enter a given fit.
    """

    layout: int
    sources: tuple[tuple[Row, ...], tuple[Row, ...]]
    responses: tuple[float, ...]
    audits: tuple[int, int]
    baselines: tuple[Baseline, ...]
