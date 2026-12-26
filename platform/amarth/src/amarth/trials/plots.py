"""Map the public split-plot file to physically verified within-plot pairs."""

import csv
from io import StringIO
from itertools import product
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

type Position = tuple[
    Annotated[int, Field(ge=1, le=18)], Annotated[int, Field(ge=1, le=4)]
]
type Allocation = tuple[Position, Position, Position, Position]


class _Plot(BaseModel):
    """Use only the allocation fields and primary response from the original TSV."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    row: int = Field(ge=1, le=18)
    col: int = Field(ge=1, le=4)
    gen: Literal["Victory", "GoldenRain", "Marvellous"]
    block: str = Field(pattern=r"^B[1-6]$")
    nitro: Literal["0", "0.2", "0.4", "0.6"]
    grain: Annotated[FiniteFloat, Field(ge=0)]

    @property
    def position(self) -> Position:
        """One physical subplot, independent of TSV row order."""
        return self.row, self.col

    @property
    def whole_plot(self) -> tuple[int, int]:
        """One main plot is a contiguous two-by-two tile in the published map."""
        return (self.row - 1) // 2, (self.col - 1) // 2


class Pair(BaseModel):
    """Extreme dose contrast with addresses in 0, 0.2, 0.4, 0.6 order."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    label: str
    positions: Allocation
    treated: FiniteFloat
    control: FiniteFloat


def pairs(data: bytes) -> tuple[Pair, ...]:
    """Admit all 72 subplots before selecting the prespecified 36 measurements."""
    if len(data) > 16384:
        raise ValueError("Oversized trial file")
    lines = csv.reader(StringIO(data.decode("utf-8")), delimiter="\t")
    if next(lines, None) != [
        "row",
        "col",
        "yield",
        "nitro",
        "gen",
        "block",
        "grain",
        "straw",
    ]:
        raise ValueError("Unexpected trial header")
    locations: set[tuple[int, int]] = set()
    assignments: dict[tuple[str, str], dict[str, _Plot]] = {}
    for fields in lines:
        if len(fields) != 8:
            raise ValueError("Incomplete subplot")
        row, col, _, dose, gen, block_id, grain, _ = fields
        item = _Plot.model_validate_strings(
            {
                "row": row,
                "col": col,
                "gen": gen,
                "block": block_id,
                "nitro": dose,
                "grain": grain,
            }
        )
        key = item.position
        plot = assignments.setdefault((item.block, item.gen), {})
        if key in locations or item.nitro in plot:
            raise ValueError("Repeated location or assignment")
        locations.add(key)
        plot[item.nitro] = item
    if len(locations) != 72:
        raise ValueError("Incomplete trial")
    result: list[Pair] = []
    for block, variety in product(
        range(1, 7), ("GoldenRain", "Marvellous", "Victory")
    ):
        group = assignments[(f"B{block}", variety)]
        if len({a.whole_plot for a in group.values()}) != 1:
            raise ValueError("Inconsistent physical pairing")
        result.append(
            Pair(
                label=f"B{block}_{variety}",
                positions=(
                    group["0"].position,
                    group["0.2"].position,
                    group["0.4"].position,
                    group["0.6"].position,
                ),
                treated=group["0.6"].grain,
                control=group["0"].grain,
            )
        )
    return tuple(result)
