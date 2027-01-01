"""Transport a fallible historical discharge comparison for one anonymous pair.

Each call uses a separate context. Revision one and tick one in [1, 2)
are relative coordinates for a single cut. They encode no calendar dates.
The observation supplies neither a structural constraint nor a causal link.
"""

import math
from time import perf_counter_ns

from amarth.knowledge.records import parse
from science.causal_memory.delivery import read_flat, read_journal


def order(first: tuple[float, ...], second: tuple[float, ...]) -> int:
    """Compare total discharge over two aligned historical windows.

    Returns:
        One if the first sum is smaller, zero if larger, or minus one for
        empty windows or an exact tie between the two computed sums.

    Raises:
        ValueError: Unequal widths, invalid measurements or sum overflow.
    """
    if len(first) != len(second) or any(
        type(value) not in (int, float) or not math.isfinite(value)
        for window in (first, second)
        for value in window
    ):
        raise ValueError("Invalid discharge windows")
    try:
        left, right = math.fsum(first), math.fsum(second)
    except OverflowError:
        raise ValueError("Discharge total out of range") from None
    return -1 if left == right else int(left < right)


def deliver(sign: int) -> tuple[int, int, int]:
    """Read the same positive lower-total observation through both readers.

    Args:
        sign: Binary historical order for aliases x and y. The lower alias
            comes first in the observation. Abstentions cannot be published.

    Returns:
        Reconstructed order and wall nanoseconds for flat and journal reads,
        respectively. Journal time includes starting the test peer.

    Raises:
        ValueError: Invalid order, absent observation or altered release.
        PermissionError: Either reader refused the observation.
        RuntimeError: Journal peer or transport failure.
    """
    if type(sign) is not int or sign not in (0, 1):
        raise ValueError("Expected a binary discharge order")
    pair = b"x\ty" if sign else b"y\tx"
    row = b"1\tlower\tput\tobserve\t" + pair + b"\tflow\tpos\t1\t2\tprior\n"
    frame = b"1\t1\tnone\n" + row
    start = perf_counter_ns()
    flat = read_flat(frame)
    middle = perf_counter_ns()
    journal = read_journal(frame)
    end = perf_counter_ns()
    if flat != row or journal != row:
        raise ValueError("Historical discharge observation mismatch")
    (observation,) = parse(journal)
    return int(observation.pair == ("x", "y")), middle - start, end - middle
