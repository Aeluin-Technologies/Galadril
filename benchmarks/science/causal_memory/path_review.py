"""Seal three exact inspection trees using the same two history readers."""

from itertools import product
from time import perf_counter_ns

from amarth.knowledge.records import Snapshot, parse
from science.causal_memory.delivery import read_flat, read_journal


def _frame(arcs: tuple[str, ...], answers: tuple[bool, ...]) -> bytes:
    lines = ["1\t10\tnone"]
    for i, (arc, yes) in enumerate(zip(arcs, answers, strict=True)):
        sign = "pos" if yes else "neg"
        lines.append(
            f"1\tr{i}\tput\tobserve\t{arc[0]}\t{arc[1]}\tline\t{sign}\t1\t51\ts{i}"
        )
    return ("\n".join(lines) + "\n").encode("ascii")


def _last(rows: Snapshot, choice: int) -> str:
    # Choice 0 and 1 are both fixed plans. Only 2 may read the second answer.
    follow = rows[1].sign == "pos" if choice == 2 else choice == 1
    return "zy" if follow else "xw"


def _certify(rows: Snapshot) -> int:
    positive = {r.pair for r in rows if r.sign == "pos"}
    negative = {r.pair for r in rows if r.sign == "neg"}
    if ("x", "y") in positive or {("x", "z"), ("z", "y")} <= positive:
        return 1
    if {("x", "y"), ("x", "z"), ("x", "w")} <= negative:
        return 0
    return -1


def seal() -> tuple[bytes, int, int]:
    """Freeze every normalized response path and check independent delivery.

    Returns:
        One row per plan and possible transcript, with total wall nanoseconds
        for each transport. A one denotes a present link. Never expose a
        graph, aliases, prior proposal or future readings to the journal.

    Raises:
        ValueError: A reader dropped or modified an authorized observation.
        PermissionError: Access was refused. Never infer absence on refusal.
    """
    flat_ns = journal_ns = 0

    def read(arcs: tuple[str, ...], answers: tuple[bool, ...]) -> Snapshot:
        nonlocal flat_ns, journal_ns
        payload = _frame(arcs, answers)
        start = perf_counter_ns()
        flat = read_flat(payload)
        middle = perf_counter_ns()
        journal = read_journal(payload)
        end = perf_counter_ns()
        flat_ns += middle - start
        journal_ns += end - middle
        if journal != flat or journal != payload.partition(b"\n")[2]:
            raise ValueError("Invalid delivery of reviewed links")
        return parse(journal)

    lines: list[str] = []
    for choice in range(3):
        for direct in (True, False):
            first = read(("xy",), (direct,))
            if _certify(first) == 1:
                lines.append(f"{choice}\t1\tstop\t1")
                continue
            for second, third in product((False, True), repeat=2):
                prefix = (direct, second)
                arc = _last(read(("xy", "xz"), prefix), choice)
                final = read(("xy", "xz", arc), (*prefix, third))
                bits = f"0{int(second)}{int(third)}"
                lines.append(f"{choice}\t{bits}\t{arc}\t{_certify(final)}")
    return ("\n".join(lines) + "\n").encode("ascii"), flat_ns, journal_ns
