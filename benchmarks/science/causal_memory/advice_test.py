"""Exercise the audit on both releases from the unchanged causal memory cases."""

import unittest
from collections.abc import Callable

from amarth.knowledge.identification import Advice, advise
from amarth.knowledge.records import parse
from science.causal_memory.cases import CHAIN, Packet, panels, revisions
from science.causal_memory.delivery import read_flat, read_journal


def _current(packet: Packet, read: Callable[[bytes], bytes]) -> Advice:
    rows = parse(read(packet.frame()))
    return advise(packet.question, rows, parse(packet.pins))


class AdviceTest(unittest.TestCase):
    """Check separation between acquisition planning and scientific truth."""

    def test_same_evidence_same_plans_even_under_false_transfer(self) -> None:
        transfers: list[Advice] = []
        for packet in panels():
            proposal = _current(packet, read_journal)
            self.assertEqual(proposal, _current(packet, read_flat))
            if packet.label in ("valid_transfer", "false_transfer"):
                transfers.append(proposal)
                self.assertEqual(proposal.conditional.adjustment, ("z",))
                self.assertEqual(proposal.without_premises.state, "open")
                self.assertEqual(proposal.without_premises.first, (("x", "z"),))
        self.assertEqual(len(transfers), 2)
        self.assertEqual(transfers[0], transfers[1])

    def test_reauthorize_before_using_revised_premises(self) -> None:
        for reader in (read_flat, read_journal):
            states: list[str] = []
            for packet in revisions():
                if packet.denied != "none":
                    with self.assertRaises(PermissionError):
                        _current(packet, reader)
                    states.append("denied")
                else:
                    states.append(_current(packet, reader).conditional.state)
            self.assertEqual(
                states,
                [
                    "adjustable",
                    "contested",
                    "adjustable",
                    "open",
                    "denied",
                    "open",
                ],
            )

    def test_targeted_review_preserves_the_uninformed_question(self) -> None:
        plan = advise(CHAIN, (), ())
        self.assertEqual(plan.initial.next_checks, (("m", "y"),))
        self.assertEqual(plan.conditional.first, (("x", "m"),))
        self.assertEqual(plan.conditional.cost, CHAIN.budget)
        self.assertEqual(plan.conditional.state, "open")
        self.assertIsNone(plan.conditional.adjustment)


if __name__ == "__main__":
    unittest.main()
