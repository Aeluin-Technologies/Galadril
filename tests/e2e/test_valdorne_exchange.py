"""Contract tests with artificial documents and no reference labels."""

import unittest
from datetime import UTC, datetime

from valdorne_court import Side, View
from valdorne_exchange import Bundle, Exchange, Phase, Trial, compare, gate


def view(side: Side, documents: dict[str, str]) -> View:
    return View(
        side=side,
        now=datetime(2027, 1, 1, tzinfo=UTC),
        revision=0,
        acts=(),
        deadlines={},
        documents=documents,
    )


class ExchangeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.city = Bundle.freeze({"mission.txt": b"city-only"})
        self.claimant = Bundle.freeze({"mail.txt": b"client-only"})
        self.petition = Bundle.freeze({"submission.pdf": b"initial"})
        self.exchange = Exchange(
            {Side.CLAIMANT: self.claimant, Side.CITY: self.city}
        )
        self.exchange.deposit("petition", self.petition)

    def test_only_served_documents_and_own_mandate(self) -> None:
        issued = self.exchange.issue(Side.CITY, view(Side.CITY, {}))
        self.assertEqual(list(issued), ["own/mission.txt", "court.json"])
        served = self.exchange.issue(
            Side.CITY, view(Side.CITY, {"petition": self.petition.digest()})
        )
        self.assertEqual(served["petition/submission.pdf"], b"initial")
        self.assertNotIn(b"client-only", served.values())

    def test_no_cross_side_no_substitution_no_mutation(self) -> None:
        for report in (
            view(Side.CLAIMANT, {}),
            view(Side.CITY, {"petition": self.city.digest()}),
            view(Side.CITY, {"reply": self.petition.digest()}),
        ):
            with self.assertRaises(ValueError):
                self.exchange.issue(Side.CITY, report)
        with self.assertRaises(ValueError):
            self.exchange.deposit("petition", self.city)
        with self.assertRaises(ValueError):
            Bundle.freeze({"../future": b"test"})
        data = {"a": b"first"}
        pinned = Bundle.freeze(data)
        data["a"] = b"last"
        self.assertNotEqual(pinned.digest(), Bundle.freeze(data).digest())

    def test_budget_boundaries_and_replication(self) -> None:
        self.assertTrue(gate(Phase.PETITION, 600000, 500000, 2000000))
        for ms in (-1, 0, 600001, True):
            self.assertFalse(gate(Phase.PETITION, ms, 500000, 2000000))
        self.assertFalse(gate(Phase.REPLY, 100, 500001, 1))
        self.assertFalse(gate(Phase.DEFENCE, 100, 1, 2000001))
        runs = [
            Trial(c, str(i) + c, "a" * 64, True)
            for c in ("single", "sol", "terra")
            for i in range(3)
        ]
        self.assertTrue(compare(runs))
        self.assertFalse(compare(runs[:-1]))
        self.assertFalse(compare([*runs[:-1], runs[0]]))
        self.assertFalse(
            compare([*runs[:-1], Trial("terra", "other", "b" * 64, True)])
        )
        self.assertFalse(
            compare([*runs[:-1], Trial("terra", "other", "a" * 64, False)])
        )


if __name__ == "__main__":
    unittest.main()
