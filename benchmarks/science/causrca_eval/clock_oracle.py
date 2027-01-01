"""Independent checks for schema-validated anonymous TimeRank prefixes."""

import csv
from collections.abc import Iterator
from math import inf, isfinite


def _events(raw: bytes) -> Iterator[tuple[float, str, bool, bytes]]:
    """Read logical CSV records while retaining each original byte span."""
    lines = raw.splitlines(keepends=True)
    records = csv.reader((s.decode("utf-8") for s in lines), strict=True)
    if next(records, None) != ["time_s", "node", "value", "type"]:
        raise ValueError("Invalid clock header")
    start = records.line_num
    for stamp, node, _, kind in records:
        try:
            when = float(stamp)
            alias = f"x{int(node[1:])}"
        except ValueError:
            raise ValueError("Invalid clock record") from None
        if not isfinite(when):
            raise ValueError("Nonfinite publication clock")
        yield (
            when,
            alias,
            kind == "Alarm",
            b"".join(lines[start : records.line_num]),
        )
        start = records.line_num


def _support(raw: bytes) -> tuple[float, set[str]]:
    """Project the last publication of each channel, including alarm resets."""
    latest: dict[str, float] = {}
    cutoff = -inf
    for when, name, alarm, _ in _events(raw):
        if alarm:
            cutoff = max(cutoff, when)
        else:
            latest[name] = when
    if cutoff == -inf:
        cutoff = inf
    return cutoff, {key for key, stamp in latest.items() if stamp < cutoff}


def verify_clock(
    raw: bytes,
    view: bytes,
    initial: tuple[str, ...],
    second: tuple[str, ...],
    inserted: tuple[str, ...],
    appended: tuple[str, ...],
) -> None:
    """Check both supports, byte-exact projection and stable ranking controls.

    The caller validates CSV schema, chronological order and worker bindings.
    A support, view or ordering mismatch raises ArithmeticError.
    """
    cutoff, original = _support(raw)
    header = raw.splitlines(keepends=True)[0]
    kept = bytearray(header)
    recovered: set[str] = set()
    for when, name, alarm, record in _events(raw):
        if alarm or when < cutoff:
            kept.extend(record)
            if not alarm and name not in original:
                recovered.add(name)
    if view != (kept if recovered else raw):
        raise ArithmeticError("Unexpected clock projection")
    replay_cutoff, expanded = _support(view)
    if replay_cutoff != cutoff or expanded != original | recovered:
        raise ArithmeticError("Inconsistent projected support")
    if len(initial) != len(original) or set(initial) != original:
        raise ArithmeticError("Initial worker support mismatch")
    if len(second) != len(expanded) or set(second) != expanded:
        raise ArithmeticError("Second worker support mismatch")

    additions = tuple(name for name in second if name in recovered)
    if appended != initial + additions:
        raise ArithmeticError("Incorrect append order")
    if len(inserted) != len(second):
        raise ArithmeticError("Incorrect insertion length")
    if tuple(name for name in inserted if name in original) != initial:
        raise ArithmeticError("Original order changed during insertion")
    for position, name in enumerate(second):
        if name in recovered and inserted[position] != name:
            raise ArithmeticError("Recovered rank changed during insertion")
