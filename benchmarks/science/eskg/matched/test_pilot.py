"""Private grader integration using invented inputs and synthetic ranking ports."""

import unittest
from contextlib import nullcontext

from grader import Arm, Outcome, pilot
from measure import History, Turn
from pilot import Campaign, Response, Variant, masked, replay, run_history
from representation.views import View


def history() -> History:
    """One real source anchor and a later competing session."""
    return History(
        question_id="private",
        question_type="private",
        question="color?",
        question_date="2020/01/01 (Wed) 10:00",
        answer="private",
        answer_session_ids=["private"],
        haystack_dates=["2020/01/01 (Wed) 09:00", "2020/01/01 (Wed) 11:00"],
        haystack_session_ids=["private", "other"],
        haystack_sessions=[
            [
                Turn(role="user", content="I like blue.", has_answer=True),
                Turn(role="assistant", content="Understood."),
            ],
            [Turn(role="user", content="I like red.")],
        ],
    )


class Synthetic:
    """A trace of the permitted input, never a production implementation."""

    def __init__(self) -> None:
        self.trace: list[tuple[tuple[str, ...], str, Arm]] = []

    def admission(self) -> nullcontext[None]:
        return nullcontext()

    def execute(
        self, arm: Arm, view: View, query: str, *, control: bool
    ) -> Response:
        self.trace.append((view.texts, query, arm))
        mode = Outcome.OK
        if arm == Arm.OFFICIAL:
            mode = (
                Outcome.GRAPH
                if any(view.triples) and not control
                else Outcome.FALLBACK
            )
        return Response(
            mode,
            tuple(range(len(view.texts))),
            tuple(len(p.anchor_text) for p in view.pieces),
        )


class PilotTest(unittest.TestCase):
    def test_stripped(self) -> None:
        """A simultaneous metadata change leaves every admitted worker request fixed."""
        source = history()
        a, b = Synthetic(), Synthetic()
        result = run_history(source, 0, Variant.ASOF, a)
        run_history(masked(source), 0, Variant.ASOF, b)
        self.assertEqual(a.trace, b.trace)
        self.assertEqual(len(a.trace), 6)
        self.assertEqual(a.trace[0][0], ("I like blue. Understood.",))
        self.assertEqual(result.scores[Arm.WALK].context, 1.0)

    def test_replay(self) -> None:
        """Abort on a single changed result following annotation substitution."""

        class Drift(Synthetic):
            def execute(
                self, arm: Arm, view: View, query: str, *, control: bool
            ) -> Response:
                result = super().execute(arm, view, query, control=control)
                return Response(
                    result.outcome, result.order[::-1], result.prefix_lengths
                )

        self.assertEqual(
            len(replay(history(), 0, Variant.P1, Synthetic).scores), 6
        )
        pair = iter((Synthetic(), Drift()))
        with self.assertRaises(ValueError):
            replay(history(), 0, Variant.P1, lambda: next(pair))

    def test_accounting_before_projection(self) -> None:
        class Unavailable(Synthetic):
            def admission(self) -> nullcontext[None]:
                raise RuntimeError("Counter unavailable")

        with self.assertRaises(RuntimeError):
            run_history(history(), 0, Variant.P2, Unavailable())

    def test_completion(self) -> None:
        """No report on an incomplete or duplicated pilot."""
        case = run_history(history(), 0, Variant.P2, Synthetic())
        self.assertIsNotNone(case.control)
        cohort = Campaign((0, 1), Variant.P2)
        cohort.add(0, case)
        with self.assertRaises(ValueError):
            cohort.add(0, case)
        with self.assertRaises(ValueError):
            cohort.summary()
        cohort.add(1, case)
        with self.assertRaises(ValueError):
            cohort.summary()
        fixed = Campaign(pilot(), Variant.P2)
        for i in pilot():
            fixed.add(i, case)
        self.assertEqual(fixed.summary().answerable, 8)
        self.assertFalse(fixed.summary().categories)
        self.assertFalse(fixed.summary().category_sizes)


if __name__ == "__main__":
    unittest.main()
