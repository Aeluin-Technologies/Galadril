"""Independent Graphalytics v1.0.5 §2.4 output validation."""

from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as csv
from numpy.typing import NDArray

IDs = NDArray[np.uint64]
Values = IDs | NDArray[np.float64]
EXACT = frozenset({"bfs", "cdlp"})
FLOATING = frozenset({"sssp", "pr", "lcc"})
ALGORITHMS = EXACT | FLOATING | {"wcc"}


def vertex_column(raw: NDArray[np.generic]) -> IDs:
    """Reject conversions, null promotion and unexpected column shapes."""
    if raw.ndim != 1 or raw.dtype != np.dtype(np.uint64):
        raise ValueError("Expected a complete unsigned vertex column")
    return np.asarray(raw, dtype=np.uint64)


def floating_column(raw: NDArray[np.generic]) -> NDArray[np.float64]:
    """Require native float64 output from the explicitly typed CSV reader."""
    if raw.ndim != 1 or raw.dtype != np.dtype(np.float64):
        raise ValueError("Expected a float64 column")
    return np.asarray(raw, dtype=np.float64)


def batches(
    path: Path, columns: dict[str, pa.DataType]
) -> pa.RecordBatchReader:
    """Parse strict space-delimited records, preserving unsigned 64-bit IDs."""
    return csv.open_csv(
        str(path),
        read_options=csv.ReadOptions(
            column_names=list(columns), block_size=4 * 1024**2
        ),
        parse_options=csv.ParseOptions(
            delimiter=" ", quote_char=False, ignore_empty_lines=False
        ),
        convert_options=csv.ConvertOptions(
            column_types=columns, null_values=[]
        ),
    )


def vertex_ids(path: Path) -> IDs:
    """Read the spec's strictly ordered EVLP vertex catalogue."""
    with batches(path, {"vertex": pa.uint64()}) as stream:
        vertices: IDs = vertex_column(
            stream.read_all().column("vertex").to_numpy()
        )
    if not vertices.size or np.any(vertices[1:] <= vertices[:-1]):
        raise ValueError("Invalid vertex order or duplicate vertex")
    return vertices


def results(path: Path, algorithm: str, vertices: IDs) -> Values:
    """Align a single output file to the exact vertex set or reject the file."""
    if algorithm not in ALGORITHMS:
        raise ValueError("Unknown algorithm")
    columns = {
        "vertex": pa.uint64(),
        "value": (pa.float64() if algorithm in FLOATING else pa.uint64()),
    }
    with batches(path, columns) as stream:
        table = stream.read_all()
    if table.num_rows != vertices.size:
        raise ValueError("Unexpected result count")
    ids = vertex_column(table.column("vertex").to_numpy())
    raw = table.column("value").to_numpy()
    output = (
        floating_column(raw) if algorithm in FLOATING else vertex_column(raw)
    )
    if not np.array_equal(ids, vertices):
        order = np.argsort(ids)
        if not np.array_equal(ids[order], vertices):
            raise ValueError("Results must cover each vertex exactly once")
        output = output[order]
    if algorithm in FLOATING:
        if np.any(np.isnan(output)) or np.any(output < 0):
            raise ValueError("Negative or invalid result")
        if algorithm != "sssp" and np.any(output > 1):
            raise ValueError("Invalid probability or coefficient")
    elif algorithm == "bfs" and np.any(
        (output >= vertices.size) & np.not_equal(output, 2**63 - 1)
    ):
        raise ValueError("Invalid depth or unreachable sentinel")
    elif algorithm == "cdlp" and not np.isin(output, vertices).all():
        raise ValueError("Unrecognized community label")
    return output


def verify(algorithm: str, expected: Values, actual: Values) -> None:
    """Check all aligned values, preserving zeros and infinite distances exactly."""
    if expected.shape != actual.shape or algorithm not in ALGORITHMS:
        raise ValueError("Incompatible results")
    if algorithm in EXACT:
        if not np.array_equal(expected, actual):
            raise ValueError("Exact result mismatch")
    elif algorithm == "wcc":
        for left, right in ((expected, actual), (actual, expected)):
            order = np.argsort(left)
            a, b = left[order], right[order]
            if np.any(np.equal(a[1:], a[:-1]) & np.not_equal(b[1:], b[:-1])):
                raise ValueError("Components were split or merged")
    else:
        finite = np.isfinite(expected)
        if not np.array_equal(np.isposinf(expected), np.isposinf(actual)):
            raise ValueError("Reachability mismatch")
        if not np.all(
            np.abs(actual[finite] - expected[finite])
            <= 0.0001 * np.abs(expected[finite])
        ):
            raise ValueError("Tolerance exceeded")


def compare(
    algorithm: str, vertices: Path, reference: Path, output: Path
) -> int:
    """Compare two complete EVLP outputs and return the validated vertex count."""
    ids = vertex_ids(vertices)
    verify(
        algorithm,
        results(reference, algorithm, ids),
        results(output, algorithm, ids),
    )
    return int(ids.size)
