"""Frame-level checks for the two-source, outcome-blind transfer."""

import unittest
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from science.allocation.panel import Pair, Row
from science.cooperation import adapt_link
from science.cooperation.linker import prepare
from science.cooperation.projection import Projected, Roster
from science.registers.flat import Flat, train_flat
from science.registers.provider import Provider, train
from science.registers.triad_reader import Batch, Request, decode, link

_TABLE = tuple(i / 64 for i in range(64))


def _frame(layout: int) -> Projected:
    """Supply opposing issue and birth signals with no assignment or response."""

    def pair(i: int, code: int) -> Pair:
        a, b, birth = (1 - int(v) for v in f"{code:03b}")
        last = (birth, 1 - birth) if layout == 0 else (1 - birth, birth)
        return Pair(f"{i:064x}", (0, 0, 0), (a, b, *last))

    def row(i: int, codes: tuple[int, int, int]) -> Row:
        a, b, c = codes
        return pair(i, a), pair(i + 1, b), pair(i + 2, c)

    left = tuple(
        row(3 * i + 1, (2, 5, 6) if i < 12 else (5, 2, 1)) for i in range(24)
    )
    right = tuple(row(3 * i + 73, (7, 7, 7)) for i in range(24))
    return Projected(layout, (left, right), (3, 3))


class AdaptLinkTest(unittest.TestCase):
    """Use actual peers and tamper only with their returned copies."""

    model: Provider
    flat: Flat

    @classmethod
    def setUpClass(cls) -> None:
        cls.model = train()
        cls.flat = train_flat()

    def test_one_transfer_per_source_and_all_readouts(self) -> None:
        calls: list[tuple[tuple[Request, ...], Batch]] = []

        def capture(items: tuple[Request, ...], rows: Roster) -> Batch:
            batch = link(items, rows)
            calls.append((items, batch))
            return batch

        data = _frame(1)
        with patch.object(adapt_link, "link", capture):
            result = adapt_link.score(data, self.model, self.flat, _TABLE)
        self.assertEqual(len(calls), 2)
        self.assertEqual((result.history, result.challenge), (0, 1))
        self.assertEqual(
            result.left.limited, (_TABLE[27],) * 12 + (_TABLE[36],) * 12
        )
        self.assertEqual(result.right.limited, (_TABLE[63],) * 24)
        self.assertEqual(
            result.left.flat,
            (self.flat.full[174],) * 12 + (self.flat.full[337],) * 12,
        )
        self.assertEqual(result.right.flat, (self.flat.full[511],) * 24)
        expected = prepare(data)
        self.assertEqual(result.roles, expected.roles)
        self.assertEqual(result.receipt, expected.mandate.receipt)
        for scores, (items, batch) in zip(
            (result.left, result.right), calls, strict=True
        ):
            self.assertEqual(len(items), 24)
            self.assertEqual(scores.wire_sha256, sha256(batch.wire).hexdigest())
            self.assertEqual(scores.elapsed_ns, batch.elapsed_ns)
            for i, record in enumerate(decode(items, batch.wire)):
                self.assertEqual(
                    scores.draws[i], sum(v in "01" for v in record.draws) / 128
                )
                self.assertEqual(scores.conditional[i], record.marginal[0])
                self.assertEqual(scores.exact[i], sum(record.exact[:2]))
                self.assertAlmostEqual(
                    scores.exact[i], sum(items[i].control()[:2]), delta=1e-12
                )
        with self.assertRaises(ValueError):
            replace(result.left, conditional=result.left.conditional[:-1])
        with self.assertRaises(ValueError):
            replace(result, roles="0" * 64)

    def test_history_can_select_either_side_and_switch_back(self) -> None:
        data = _frame(0)
        switched = replace(
            data, sources=(data.sources[1], data.sources[0]), audits=(3, 1)
        )
        result = adapt_link.score(switched, self.model, self.flat, _TABLE)
        self.assertEqual((result.history, result.challenge), (1, 0))
        self.assertEqual(result.left.limited, (_TABLE[63],) * 24)
        stable = replace(data, audits=(3, 1))
        kept = adapt_link.score(stable, self.model, self.flat, _TABLE)
        self.assertEqual((kept.history, kept.challenge), (1, 1))
        self.assertEqual(result.left.wire_sha256, kept.right.wire_sha256)

    def test_bad_control_or_model_fails_before_transport(self) -> None:
        data = _frame(1)
        for table in (_TABLE[:-1], (*_TABLE[:-1], float("nan")), (1.1,) * 64):
            with self.assertRaises(ValueError):
                adapt_link.score(data, self.model, self.flat, table)
        with self.assertRaises(ValueError):
            adapt_link.score(
                data, replace(self.model, artifact=b"x"), self.flat, _TABLE
            )

    def test_truncated_or_substituted_wire_never_releases_scores(self) -> None:
        data = _frame(0)

        def corrupt(items: tuple[Request, ...], rows: Roster) -> Batch:
            batch = link(items, rows)
            return replace(batch, wire=batch.wire[:-1])

        with (
            patch.object(adapt_link, "link", corrupt),
            self.assertRaises(ValueError),
        ):
            adapt_link.score(data, self.model, self.flat, _TABLE)


if __name__ == "__main__":
    unittest.main()
