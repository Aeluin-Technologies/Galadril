"""Measure knowledge, representation and incremental reuse separately."""

import hashlib
import unittest
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Literal

from amarth.knowledge.records import Snapshot, parse
from amarth.knowledge.reuse import Decision, Question, Review
from pydantic import TypeAdapter
from science.causal_memory.cases import FORK, SECOND, Packet, panels, revisions
from science.causal_memory.delivery import read_flat, read_journal
from science.evidence import publish

type Arm = Literal["alone", "flat", "eskg"]


@dataclass(frozen=True)
class Result:
    """One conditional result, preserving status, review evidence and work."""

    decision: Decision
    reused: bool
    price: int | None
    estimate: float | None
    projection_ns: int = field(compare=False)


@dataclass(frozen=True)
class Return:
    """The entire snapshot or an explicit refusal, with read cost."""

    digest: str | None
    results: tuple[Result, ...]
    delivery_ns: int = field(compare=False)


@dataclass(frozen=True)
class Comparison:
    """Both truth labels and calibration clocks stay outside the consumer."""

    packet: Packet
    frame_sha256: str
    alone: Return
    flat: Return
    eskg: Return


def _slope(question: Question, decision: Decision) -> float | None:
    # Population regression, separate from the structural decision. No
    # access to the generating direction or to the case identifier.
    if decision.adjustment is None:
        return None
    if question == FORK:
        if decision.adjustment == ("z",):
            return (2 - 0.5 * 2.5) / (1 - 0.5**2)
        if decision.adjustment == ():
            return 2.0
    elif decision.adjustment == ():
        return 0.5**2
    raise ValueError("Unregistered adjustment set")


def _project(
    review: Review, question: Question, rows: Snapshot, pins: Snapshot
) -> Result:
    start = perf_counter_ns()
    result, reused = review.refresh(question, rows, pins)
    elapsed = perf_counter_ns() - start
    if result != question.evaluate(rows, pins):
        raise AssertionError(
            "Selective update differs from complete calculation"
        )
    price = min(
        (p for a, b, p in question.prices if (a, b) in result.next_checks),
        default=None,
    )
    return Result(result, reused, price, _slope(question, result), elapsed)


class Session:
    """One reader and one private memo per question, discarded on any error."""

    def __init__(self, arm: Arm) -> None:
        self.arm = arm
        self.primary = Review()
        self.secondary = Review()

    def _read(self, packet: Packet) -> bytes:
        if self.arm == "alone":
            return b""
        reader = read_flat if self.arm == "flat" else read_journal
        return reader(packet.frame())

    def run(self, packet: Packet, paired: bool) -> Return:
        """Authorize before every use, including a possible memo hit."""
        start = perf_counter_ns()
        delivered = False
        try:
            try:
                raw = self._read(packet)
            except PermissionError:
                return Return(None, (), perf_counter_ns() - start)
            rows = parse(raw)
            pins = parse(packet.pins) if self.arm != "alone" else ()
            elapsed = perf_counter_ns() - start
            results = (_project(self.primary, packet.question, rows, pins),)
            if paired:
                results += (_project(self.secondary, SECOND, rows, pins),)
            out = Return(hashlib.sha256(raw).hexdigest(), results, elapsed)
            delivered = True
            return out
        finally:
            if not delivered:
                self.primary.clear()
                self.secondary.clear()


def _compare(
    packets: tuple[Packet, ...], paired: bool
) -> tuple[Comparison, ...]:
    a, f, e = Session("alone"), Session("flat"), Session("eskg")
    return tuple(
        Comparison(
            p,
            hashlib.sha256(p.frame()).hexdigest(),
            a.run(p, paired),
            f.run(p, paired),
            e.run(p, paired),
        )
        for p in packets
    )


class ComparisonTest(unittest.TestCase):
    """Check equivalence of evidence and results against separate fixed oracles."""

    def _verify_primary(self, item: Comparison) -> None:
        packet = item.packet
        baseline = item.alone.results[0]
        self.assertIsNone(baseline.estimate)
        self.assertEqual(
            len(baseline.decision.plan.graphs),
            2 if packet.question == FORK else 3,
        )
        self.assertEqual(item.flat, item.eskg)
        if not packet.members:
            self.assertIsNone(item.eskg.digest)
            self.assertEqual(item.eskg.results, ())
            return
        result = item.eskg.results[0]
        self.assertEqual(len(result.decision.plan.graphs), packet.members)
        if packet.members != 1:
            self.assertIsNone(result.estimate)
        elif packet.label == "false_transfer":
            self.assertEqual((result.estimate, packet.truth), (1.0, 2.0))
        else:
            self.assertEqual(result.estimate, packet.truth)

    def test_compare_three_deliveries(self) -> None:
        fixed = tuple(_compare((case,), False)[0] for case in panels())
        sequence = _compare(revisions(), True)
        publish(
            "comparison.json",
            TypeAdapter(tuple[Comparison, ...]).dump_json(
                fixed + sequence, indent=2
            ),
        )
        for item in fixed + sequence:
            with self.subTest(case=item.packet.label):
                self._verify_primary(item)
        answers = {item.packet.label: item.eskg.results[0] for item in fixed}
        self.assertEqual(answers["supported"].decision.competitors, ("d",))
        self.assertEqual(answers["partial"].decision.next_checks, (("x", "m"),))
        self.assertEqual(
            (fixed[1].alone.results[0].price, answers["partial"].price), (1, 2)
        )
        self.assertIsNone(answers["supported"].price)
        self.assertEqual(
            answers["valid_transfer"].decision,
            answers["false_transfer"].decision,
        )
        self.assertTrue(sequence[1].eskg.results[0].decision.contested)
        self._verify_refresh(sequence)

    def _verify_refresh(self, sequence: tuple[Comparison, ...]) -> None:
        for index, item in enumerate(sequence):
            if item.packet.members == 0:
                continue
            main, other = item.eskg.results
            self.assertFalse(main.reused)
            self.assertEqual(other.reused, index in (1, 2, 3))
            self.assertEqual(len(other.decision.plan.graphs), 2)
        self.assertEqual(
            sum(r.reused for item in sequence for r in item.alone.results), 10
        )


if __name__ == "__main__":
    unittest.main()
