"""One immutable replay packet and one bounded child per selector."""

import os
import re
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from pydantic import TypeAdapter
from science.cooperation.projection import Projected

MAX_BYTES = 10 * 1024 * 1024
_KEY = re.compile("[a-zA-Z_]{1,32}")
_PROJECTION = TypeAdapter(Projected)
_ROW = TypeAdapter(
    tuple[str, dict[str, tuple[float, ...]], tuple[float, ...], bytes | None]
)


@dataclass(frozen=True, slots=True, init=False)
class Panel:
    """Snapshot one verified projection with every score and 24 responses.

    The fourth JSON field is the canonical UTF-8 blind projection including
    layout and both historical audit counts. Null is reserved for legacy
    unit fixtures. Authentication of role and history receipts is upstream.
    The canonical bytes are frozen at construction. Each scores lookup
    returns a separate dictionary so caller mutations cannot change the run.
    """

    source: str
    responses: tuple[float, ...]
    projection: bytes | None
    wire: bytes

    def __init__(
        self,
        source: str,
        scores: dict[str, tuple[float, ...]],
        responses: tuple[float, ...],
        projection: bytes | None = None,
    ) -> None:
        if (
            not re.fullmatch("[0-9a-f]{64}", source)
            or len(responses) != 24
            or not all(isfinite(y) and type(y) is not bool for y in responses)
            or len(scores) > 64
            or any(
                not _KEY.fullmatch(key)
                or len(row) != 24
                or any(type(p) is bool or not 0 <= p <= 1 for p in row)
                for key, row in scores.items()
            )
        ):
            raise ValueError("Invalid selector panel")
        if projection is not None and (
            type(projection) is not bytes
            or sha256(projection).hexdigest() != source
            or _PROJECTION.dump_json(
                _PROJECTION.validate_json(projection, strict=True)
            )
            != projection
        ):
            raise ValueError("Invalid or substituted blind projection")
        ordered = {
            k: tuple(float(p) for p in scores[k]) for k in sorted(scores)
        }
        outcomes = tuple(float(y) for y in responses)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "responses", outcomes)
        object.__setattr__(self, "projection", projection)
        object.__setattr__(
            self,
            "wire",
            _ROW.dump_json((source, ordered, outcomes, projection)),
        )

    @property
    def scores(self) -> dict[str, tuple[float, ...]]:
        """Return a private copy of the precommitted selector scores."""
        return _ROW.validate_json(self.wire, strict=True)[1]


def _packet(panels: tuple[Panel, ...], selector: str) -> bytes:
    if (
        not _KEY.fullmatch(selector)
        or not 1 <= len(panels) <= 200
        or len({p.source for p in panels}) != len(panels)
        or len({p.projection is None for p in panels}) != 1
        or len({selector} | {k for p in panels for k in p.scores}) > 64
    ):
        raise ValueError("Invalid selector or roster")
    packet = b"".join(p.wire + b"\n" for p in panels)
    if len(packet) > MAX_BYTES:
        raise ValueError("Oversized selector input")
    return packet


def unpack(raw: bytes, selector: str) -> tuple[Panel, ...]:
    """Reject duplicate keys and noncanonical framing before fitting."""
    if len(raw) > MAX_BYTES or not 1 <= raw.count(b"\n") <= 200:
        raise ValueError("Invalid selector framing")
    panels = tuple(
        Panel(*_ROW.validate_json(line, strict=True))
        for line in raw.splitlines()
    )
    if _packet(panels, selector) != raw:
        raise ValueError("Noncanonical selector input")
    return panels


@dataclass(frozen=True, slots=True)
class Result:
    """One supported pair of estimates or an explicit refusal."""

    source: str
    status: str
    estimate: float | None
    direct: float | None
    amarth_ns: int
    direct_ns: int

    def __post_init__(self) -> None:
        if self.status == "conditional":
            if (
                self.estimate is None
                or self.direct is None
                or not isfinite(self.estimate)
                or not isfinite(self.direct)
                or not isclose(
                    self.estimate, self.direct, abs_tol=1e-9, rel_tol=0
                )
                or min(self.amarth_ns, self.direct_ns) < 0
            ):
                raise ValueError("Invalid paired estimate")
        elif (
            self.status not in ("provider_error", "unresolved", "no_overlap")
            or self.estimate is not None
            or self.direct is not None
            or self.amarth_ns != 0
            or self.direct_ns != 0
        ):
            raise ValueError("Invalid refusal")


@dataclass(frozen=True, slots=True)
class Reply:
    """Bind the child measurements to the selector and common packet."""

    digest: str
    selector: str
    results: tuple[Result, ...]
    cpu_ns: int
    rss_kib: int


REPLY = TypeAdapter(Reply)


@dataclass(frozen=True, slots=True)
class Batch:
    """Validated results and observed standalone Linux process consumption."""

    results: tuple[Result, ...]
    digest: str
    cpu_ns: int
    wall_ns: int
    rss_kib: int

    @property
    def costs(self) -> dict[str, int]:
        """Report child CPU and peak RSS through fitting and full dispatch wall."""
        return {
            "cpu_ns": self.cpu_ns,
            "wall_ns": self.wall_ns,
            "rss_kib": self.rss_kib,
        }


def _matches(panel: Panel, selector: str, result: Result) -> bool:
    """Independently check the child decision against the committed cohort."""
    if result.source != panel.source:
        return False
    scores = panel.scores.get(selector)
    if scores is None:
        return result.status == "provider_error"
    if 0.5 in scores:
        return result.status == "unresolved"

    treated: list[float] = []
    controls: list[float] = []
    for score, response in zip(scores, panel.responses, strict=True):
        group = treated if score > 0.5 else controls
        group.append(response)
    if not treated or not controls:
        return result.status == "no_overlap"

    try:
        contrast = fmean(treated) - fmean(controls)
    except OverflowError as error:
        raise ValueError("Unrepresentable cohort mean") from error
    return (
        result.status == "conditional"
        and result.estimate is not None
        and result.direct is not None
        and isclose(result.estimate, contrast, abs_tol=1e-9, rel_tol=0)
        and isclose(result.direct, contrast, abs_tol=1e-9, rel_tol=0)
    )


def run(panels: tuple[Panel, ...], selector: str) -> Batch:
    """Run one frozen selector with no retry and reject incomplete replies.

    Raises:
        ValueError: Invalid inputs, resource accounting or comparison.
        subprocess.SubprocessError: The process failed or exceeded its deadline.
        OSError: Launch or scratch allocation failed.
    """
    packet = _packet(panels, selector)
    digest = sha256(packet).hexdigest()
    binary = Path.cwd() / "benchmarks/science/cooperation/isolated_fit"
    with TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as home:
        start = perf_counter_ns()
        process = subprocess.run(
            [str(binary), selector],
            input=packet,
            stdout=subprocess.PIPE,
            env={
                "PATH": "/usr/bin:/bin",
                "LC_ALL": "C.UTF-8",
                "HOME": home,
                "TMPDIR": home,
                "TEST_TMPDIR": home,
                "OPENBLAS_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
                "NUMEXPR_NUM_THREADS": "1",
                "BLIS_NUM_THREADS": "1",
            },
            timeout=300,
            check=True,
        )
        wall = perf_counter_ns() - start
    return validate_batch(panels, selector, digest, process.stdout, wall)


def validate_batch(
    panels: tuple[Panel, ...], selector: str, digest: str, raw: bytes, wall: int
) -> Batch:
    """Check a child reply against the original packet and elapsed nanoseconds.

    Raises:
        ValueError: If packet integrity, accounting, refusals or estimates fail.
    """
    if (
        len(raw) > 65536
        or type(wall) is not int
        or not 0 < wall <= 300_000_000_000
    ):
        raise ValueError("Selector exceeded its output or time budget")
    reply = REPLY.validate_json(raw, strict=True)
    if (
        REPLY.dump_json(reply) != raw
        or reply.digest != digest
        or digest != sha256(_packet(panels, selector)).hexdigest()
        or reply.selector != selector
        or not 0 < reply.cpu_ns <= 180_000_000_000
        or not 0 < reply.rss_kib <= 8 * 1024 * 1024
        or len(reply.results) != len(panels)
        or any(
            not _matches(panel, selector, result)
            for panel, result in zip(panels, reply.results, strict=True)
        )
    ):
        raise ValueError("Inconsistent selector reply")
    return Batch(reply.results, digest, reply.cpu_ns, wall, reply.rss_kib)
