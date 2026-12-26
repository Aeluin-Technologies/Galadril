"""Synthetic invariants for the annotation-free representation boundary."""

import itertools
import unittest

from pydantic import ValidationError
from views import Session, Time, Turn, Unit, project, timestamp

JAN = "2024/01/01 (Mon) 00:00"
FEB = "2024/02/01 (Thu) 12:00"
MAR = "2024/03/01 (Fri) 00:00"


def user(text: str) -> Turn:
    return Turn(role="user", content=text)


def session(*texts: str, stamp: str = JAN) -> Session:
    return Session(stamp=stamp, turns=tuple(user(t) for t in texts))


class Representation(unittest.TestCase):
    """The coordinator owns time, occurrence identity and annotations."""

    def test_strict_wire(self) -> None:
        for data in (
            '{"role":"user","content":"x","has_answer":true}',
            '{"role":"assistant","content":1}',
            '{"role":"system","content":"ignored"}',
        ):
            with self.assertRaises(ValidationError):
                Turn.model_validate_json(data)
        for value in (JAN + "Z", "2024/01/01", "2024/02/31 (Thu) 00:00"):
            with self.assertRaises(ValueError):
                timestamp(value)

    def test_cut_before_views(self) -> None:
        a = session("first", stamp=FEB)
        b = session("earlier")
        late = session("I visited Milan.", stamp=MAR)
        admitted = project((a, b, a), FEB, time=Time.ASOF)
        changed = project((late, a, b, a), FEB, time=Time.ASOF)
        self.assertEqual(admitted.texts, ("earlier", "first", "first"))
        self.assertEqual(admitted.texts, changed.texts)
        self.assertEqual(admitted.origins, (1, 0, 2))
        self.assertEqual(changed.origins, (2, 1, 3))
        self.assertEqual(project((late,), FEB, time=Time.ASOF).texts, ())

    def test_disjoint_spans(self) -> None:
        for n in range(1, 15):
            turns = tuple(f"word{i}   Δ" for i in range(n))
            row = session(*turns)
            split = project((row,), JAN, unit=Unit.HALF)
            self.assertEqual(
                " ".join(split.texts), project((row,), JAN).texts[0]
            )
            self.assertEqual(
                [i for p in split.pieces for i in range(p.first, p.end)],
                list(range(n)),
            )
            self.assertLessEqual(len(split.pieces), 2)
        self.assertEqual(
            project((session("a", "b", "c"),), JAN, unit=Unit.HALF).texts,
            ("a", "b c"),
        )

    def test_pool_exhaustive(self) -> None:
        rows = (session("a", "b"), session("a", "b"), session("c"))
        view = project(rows, JAN, unit=Unit.HALF)
        for order in itertools.permutations(range(5)):
            seen = tuple(dict.fromkeys(i // 2 for i in order))
            self.assertEqual(view.pool(order), seen)
        for malformed in ((0, 1, 2, 3, 3), (-1, 1, 2, 3, 4), (5,)):
            with self.assertRaises(ValueError):
                view.pool(malformed)

    def test_time_and_exchanges(self) -> None:
        late = Session(
            stamp="2024/01/01 (Mon) 00:01",
            turns=(
                Turn(role="assistant", content="lead"),
                user("one"),
                user("two"),
                Turn(role="assistant", content="three"),
                Turn(role="assistant", content="tail"),
            ),
        )
        early = session("earlier")
        rows = (late, early)
        self.assertEqual(project(rows, JAN).origins, (0, 1))
        self.assertEqual(project(rows, JAN, time=Time.SORTED).origins, (1, 0))
        self.assertEqual(project(rows, JAN, time=Time.ASOF).origins, (1,))
        self.assertEqual(
            project(rows, JAN, unit=Unit.EXCHANGE).texts,
            ("lead", "one", "two three", "tail", "earlier"),
        )
        self.assertEqual(
            project(rows, JAN, unit=Unit.TURN).texts,
            ("lead", "one", "two", "three", "tail", "earlier"),
        )
        with self.assertRaises(ValueError):
            project((session("future", stamp=FEB),), JAN)
        with self.assertRaises(ValueError):
            project((session("later", stamp=FEB), early), MAR)

    def test_negated_and_partial(self) -> None:
        row = session("I am not home. I like cake", "x.I visited Milan.")
        view = project((row,), JAN, enrich=True)
        self.assertEqual(view.triples, ((("I", "am not", "home"),),))

    def test_literal_only(self) -> None:
        content = "I love tea. I do not like  coffee! I like cake?"
        history = Session(
            stamp=JAN,
            turns=(
                user(content),
                Turn(role="assistant", content="I love coffee."),
            ),
        )
        view = project((history,), JAN, enrich=True)
        self.assertEqual(
            view.triples,
            ((("I", "love", "tea"), ("I", "do not like", "coffee")),),
        )
        self.assertEqual(
            [content[a.start : a.end] for a in view.pieces[0].anchors],
            ["I love tea.", "I do not like  coffee!"],
        )
        self.assertEqual(project((history,), JAN).triples, ((),))
        self.assertEqual(
            view.pieces[0].anchor_text, project((history,), JAN).texts[0]
        )
        self.assertEqual(
            view.texts[0],
            "I love tea. I do not like coffee! " + view.pieces[0].anchor_text,
        )

    def test_limits(self) -> None:
        row = session(*(f"I bought {i}." for i in range(10)))
        view = project((row,), JAN, enrich=True)
        self.assertEqual(
            [a.turn for a in view.pieces[0].anchors], list(range(8))
        )
        self.assertEqual(view.pieces[0].overflow, 2)
        self.assertEqual(view.triples[0][-1], ("I", "bought", "7"))
        self.assertEqual(
            project((session("I bought ..."),), JAN, enrich=True).triples, ((),)
        )
        with self.assertRaises(ValueError):
            project((row,) * 513, JAN)
        with self.assertRaises(ValueError):
            project((session(" "),), JAN)
        with self.assertRaises(ValueError):
            project((session("Δ" * 524289),), JAN)


if __name__ == "__main__":
    unittest.main()
