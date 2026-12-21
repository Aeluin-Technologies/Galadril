"""Private study design. Trial names and held-out outcomes never cross the wire."""

import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, FiniteFloat

from science.contracts import Edge, Observation

type Task = Literal["discovery", "expert", "autonomous", "forecast"]
SEED = 15876410


class _Result(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Graph(_Result):
    """Estimated directed lag graph."""

    edges: tuple[Edge, ...]


class Ranking(_Result):
    """Ordered channel identifiers."""

    ranking: tuple[str, ...]


class Points(_Result):
    """A fixed-origin forecast."""

    points: tuple[FiniteFloat, ...]


class Rejected(_Result):
    """A refusal is a result, never a successful empty graph."""

    error: Literal[
        "invalid_case", "rank_deficient", "residual_scale", "unmatched_cadence"
    ]


class Receipt(_Result):
    """Digest binds each response to the exact protocol bytes."""

    sha256: str
    prediction: Graph | Ranking | Points | Rejected


@dataclass(frozen=True)
class Trial:
    """One private scoring key and its permitted method inputs."""

    key: str
    task: Task
    training: tuple[Observation, ...]
    incident: tuple[Observation, ...] = ()
    expert: tuple[Edge, ...] = ()
    channel: str = ""
    order: int = 0
    targets: tuple[float, ...] = ()
    unavailable: bool = False

    def __post_init__(self) -> None:
        if self.expert and self.task != "expert":
            raise ValueError("Invalid graph access")
        if self.unavailable:
            return
        if not self.training:
            raise ValueError("Invalid training or graph access")
        if bool(self.incident) != (self.task in ("expert", "autonomous")):
            raise ValueError("Invalid diagnostic window")
        if bool(self.targets) != (self.task == "forecast") or bool(
            self.channel
        ) != bool(self.targets):
            raise ValueError("Incomplete forecast contract")

    def encode(self) -> bytes:
        """Use an allowlist independent of private ledger fields."""
        if self.unavailable:
            raise ValueError("No complete observation window")
        payload: dict[str, object] = {
            "task": self.task,
            "seed": SEED,
            "rows": [asdict(row) for row in self.training],
        }
        if self.task in ("autonomous", "discovery"):
            payload["max_lag"] = 3
        if self.incident:
            payload["incident"] = [asdict(row) for row in self.incident]
        if self.task == "expert":
            payload["edges"] = [asdict(edge) for edge in self.expert]
        if self.task == "forecast":
            payload.update(
                channel=self.channel,
                order=self.order,
                horizon=len(self.targets),
            )
        return json.dumps(
            payload, separators=(",", ":"), allow_nan=False
        ).encode()

    def parse(self, data: bytes) -> Receipt:
        """Reject swapped results, unbound aliases and malformed horizons."""
        receipt = Receipt.model_validate_json(data)
        if receipt.sha256 != sha256(self.encode()).hexdigest():
            raise ValueError("Response bound to different inputs")
        result = receipt.prediction
        names = set(dict(self.training[0].values))
        if isinstance(result, Rejected):
            return receipt
        if isinstance(result, Graph):
            pairs = {(e.source, e.target) for e in result.edges}
            valid = (
                self.task == "discovery"
                and len(pairs) == len(result.edges)
                and all(
                    e.source in names
                    and e.target in names
                    and e.source != e.target
                    and 1 <= e.lag <= 3
                    for e in result.edges
                )
            )
        elif isinstance(result, Points):
            valid = self.task == "forecast" and len(result.points) == len(
                self.targets
            )
        else:
            valid = (
                self.task in ("expert", "autonomous")
                and set(result.ranking) == names
                and len(result.ranking) == len(names)
            )
        if not valid:
            raise ValueError("Incompatible response")
        return receipt


def future(key: str, rows: tuple[Observation, ...]) -> Iterator[Trial]:
    """Withhold four raw intervals per channel before fitting each baseline."""
    if len(rows) < 132:
        raise ValueError("Short forecast block")
    for channel, _ in rows[-1].values:
        train = tuple(
            Observation(
                r.index, r.timestamp, ((channel, dict(r.values)[channel]),)
            )
            for r in rows[-132:-4]
        )
        values = tuple(dict(r.values)[channel] for r in rows[-4:])
        missing = not all(values) or any(not r.values[0][1] for r in train)
        target = () if missing else tuple(map(float, values))
        for order in (0, 3):
            yield Trial(
                key,
                "forecast",
                train,
                channel=channel,
                order=order,
                targets=target,
                unavailable=missing,
            )
