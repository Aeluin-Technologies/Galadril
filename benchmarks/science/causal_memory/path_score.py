"""Private, offline reader for two disjoint signed BuildBuddy releases."""

import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from itertools import permutations
from pathlib import Path

from science.causal_memory.score_noisy import score

type Tree = dict[tuple[int, str], tuple[str, int]]


@dataclass(frozen=True)
class Report:
    """All valid pairs and the unconditional eligibility and success ledger."""

    paths: bytes
    counts: Counter[str]


def _edge(mask: int, a: int, b: int) -> int:
    return mask >> (4 * a + b) & 1


def _reachable(mask: int, x: int, y: int) -> int:
    seen = {x}
    for _ in range(3):
        seen |= {b for a in seen for b in range(4) if _edge(mask, a, b)}
    return int(y in seen)


def _tree(raw: bytes) -> Tree:
    result: Tree = {}
    for line in raw.decode("ascii").splitlines():
        arm, bits, last, value = line.split("\t")
        key = (int(arm), bits)
        if key in result or key[0] not in range(3):
            raise ValueError("Invalid tree")
        if bits == "1":
            if (last, value) != ("stop", "1"):
                raise ValueError("Missing direct stop")
        elif bits not in ("000", "001", "010", "011"):
            raise ValueError("Invalid transcript")
        else:
            yes = bits[1] == "1"
            follow = yes if key[0] == 2 else bool(key[0])
            if last != ("zy" if follow else "xw"):
                raise ValueError("Unregistered third question")
            expected = int(yes) if yes == follow and bits[1] == bits[2] else -1
            if int(value) != expected:
                raise ValueError("Invalid certificate")
        result[key] = (last, int(value))
    if len(result) != 15:
        raise ValueError("Incomplete tree")
    return result


def _review(
    tree: Tree, g: int, x: int, y: int, z: int, w: int, mode: int
) -> int:
    if _edge(g, x, y):
        return tree[mode, "1"][1]
    prefix = f"0{_edge(g, x, z)}"
    last = tree[mode, prefix + "0"][0]
    bit = _edge(g, z, y) if last == "zy" else _edge(g, x, w)
    return tree[mode, prefix + str(bit)][1]


def _choice(p: int, x: int, y: int, lo: int, hi: int) -> tuple[int, int]:
    for z, w in ((lo, hi), (hi, lo)):
        if _edge(p, x, z) and _edge(p, z, y):
            return z, w
    return lo, hi


def _grade(
    tree: Tree, p: int, g: int, x: int, y: int, tally: Counter[str]
) -> tuple[int, ...]:
    lo, hi = sorted(set(range(4)) - {x, y})
    z, w = _choice(p, x, y, lo, hi)
    truth, initial = _reachable(g, x, y), _reachable(p, x, y)
    arms = (
        ("fixed", z, w, _edge(p, x, z)),
        ("adaptive", z, w, 2),
        ("small", lo, hi, 2),
        ("large", hi, lo, 2),
        ("fixed_small", lo, hi, _edge(p, x, lo)),
        ("fixed_large", hi, lo, _edge(p, x, hi)),
        ("always_exit", z, w, 0),
        ("always_relay", z, w, 1),
    )
    outcomes: list[int] = []
    for name, a, b, choice in arms:
        answer = _review(tree, g, x, y, a, b, choice)
        if answer not in (-1, truth):
            raise ValueError("Unsound path answer")
        tally[name] += int(answer == truth)
        outcomes.append(answer)
    fixed, adaptive, small, large = outcomes[:4]
    paid = 1 if _edge(g, x, y) else 3
    if fixed != -1 and fixed != adaptive:
        raise ValueError("Unexpected fixed advantage")
    if fixed != adaptive:
        tally["saved_path" if truth else "saved_cut"] += 1
    tally["inspections"] += paid
    tally["initial"] += int(initial == truth)
    tally["proposed_links"] += _edge(p, x, y)
    tally["reference_links"] += _edge(g, x, y)
    tally["matched_links"] += _edge(p, x, y) * _edge(g, x, y)
    return (x, y, truth, initial, fixed, adaptive, small, large, paid)


def _check(mask: int) -> None:
    if not 0 <= mask <= 65535 or mask & 0x8421:
        raise ValueError("Invalid directed mask")


def combine(plans: bytes, policies: bytes, reference: bytes) -> Report:
    """Match all ordinals, retaining absent and failed panels as unanswered.

    Raises:
        ValueError: Any release mismatch or failed structural invariant.
    """
    tree = _tree(policies)
    tally: Counter[str] = Counter()
    lines: list[str] = []
    left, right = (
        plans.decode("ascii").splitlines(),
        reference.decode("ascii").splitlines(),
    )
    if not 1 <= len(left) <= 123:
        raise ValueError("Incorrect roster size")
    for i, (lrow, rrow) in enumerate(zip(left, right, strict=True)):
        index, status, mask, clock = lrow.split("\t")
        ordinal, actual = rrow.split("\t")
        p, g = int(mask), int(actual)
        _check(g)
        if index != str(i) or ordinal != index or int(clock) < 0:
            raise ValueError("Inconsistent panel release")
        tally["panels"] += 1
        tally["questions"] += 12
        if status in ("empty", "failed") and p == -1:
            tally[status] += 1
            continue
        if status != "ok":
            raise ValueError("Invalid panel outcome")
        _check(p)
        tally["ok"] += 1
        for x, y in permutations(range(4), 2):
            data = (i, p, g, *_grade(tree, p, g, x, y, tally))
            lines.append("\t".join(map(str, data)))
    return Report(
        ("\n".join(lines) + "\n").encode("ascii") if lines else b"", tally
    )


def main() -> None:
    """Grade an already authenticated archive in a fresh private directory."""
    costs = Path("costs.tsv").read_text(encoding="ascii").strip().split("\t")
    data = combine(
        Path("plans.tsv").read_bytes(),
        Path("policies.tsv").read_bytes(),
        Path("topology.tsv").read_bytes(),
    )
    if len(costs) != 7 or int(costs[1]) != data.counts["panels"]:
        raise ValueError("Panel manifest mismatch")
    noisy = Path("noisy.tsv").read_bytes()
    if (
        sha256(noisy).hexdigest()
        != Path("oracle.sha256").read_text(encoding="ascii").strip()
    ):
        raise ValueError("Forecast differs from the exhaustive reader")
    with Path("paths.tsv").open("xb") as file:
        file.write(data.paths)
    with Path("counts.json").open("x") as output:
        print(json.dumps(data.counts, sort_keys=True), file=output)
    if data.paths:
        assessed = score(noisy, data.paths)
        with Path("probability.json").open("xb") as file:
            file.write(assessed)


if __name__ == "__main__":
    main()
