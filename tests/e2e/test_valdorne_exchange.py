"""Contract tests with artificial documents and no reference labels."""

import hashlib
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


class PublicationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pdf = b"%PDF-1.7\nbrief\n%%EOF"
        self.original = b"%PDF-1.5\noriginal\n%%EOF"
        self.photo = b"\x89PNG\r\n\x1a\nphoto"
        self.pin = hashlib.sha256(self.original).hexdigest()
        self.image_pin = hashlib.sha256(self.photo).hexdigest()
        self.exchange = Exchange(
            {
                Side.CITY: Bundle.freeze(
                    {
                        "A.pdf": self.original,
                        "copy.pdf": self.original,
                        "B.png": self.photo,
                        "private/notes.pdf": self.original,
                        "mission.md": self.original,
                        "wrong.png": self.original,
                        "false.pdf": b"text",
                        "unlisted.pdf": b"%PDF-1.7\nprivate note\n%%EOF",
                    }
                ),
                Side.CLAIMANT: Bundle.freeze(
                    {"A.pdf": self.pdf, "other.pdf": self.original}
                ),
            }
        )

    def test_only_selected_originals_reach_the_other_party_after_service(
        self,
    ) -> None:
        result = self.exchange.publication(
            Side.CITY,
            self.pdf,
            [(1, "B.png", self.image_pin), (2, "A.pdf", self.pin)],
        )
        self.assertEqual(
            dict(result.entries),
            {
                "brief.pdf": self.pdf,
                "E01.png": self.photo,
                "E02.pdf": self.original,
            },
        )
        served = view(Side.CLAIMANT, {"response": result.digest()})
        with self.assertRaises(ValueError):
            self.exchange.issue(Side.CLAIMANT, served)
        self.exchange.deposit("response", result)
        before = self.exchange.issue(Side.CLAIMANT, view(Side.CLAIMANT, {}))
        self.assertFalse(any(key.startswith("response/") for key in before))
        after = self.exchange.issue(Side.CLAIMANT, served)
        self.assertEqual(
            {key: after[key] for key in after.keys() - before.keys()},
            {"response/" + name: value for name, value in result.entries},
        )

    def test_internal_review_cannot_be_substituted_for_a_frozen_publication(
        self,
    ) -> None:
        public = self.exchange.publication(Side.CITY, self.pdf, [])
        for name in ("notes.json", "private/memo.txt", "E01.pdf", "brief.pdf"):
            hidden = Bundle.freeze(
                {**dict(public.entries), name: b"%PDF-1.7 private review"}
            )
            with self.assertRaises(ValueError):
                self.exchange.deposit("altered", hidden)
            with self.assertRaises(ValueError):
                self.exchange.issue(
                    Side.CLAIMANT,
                    view(Side.CLAIMANT, {"altered": hidden.digest()}),
                )
        self.exchange.deposit("public", public)
        served = self.exchange.issue(
            Side.CLAIMANT, view(Side.CLAIMANT, {"public": public.digest()})
        )
        self.assertNotIn(b"private review", b"".join(served.values()))

    def test_follow_up_numbering_and_no_attachments(self) -> None:
        brief = self.exchange.publication(Side.CLAIMANT, self.pdf, [])
        self.assertEqual(brief.entries, (("brief.pdf", self.pdf),))
        for start in (1, 9, 10, 19, 100, 9999):
            files = self.exchange.publication(
                Side.CITY,
                self.pdf,
                [(start, "A.pdf", self.pin)],
                first_number=start,
            )
            self.assertEqual(
                dict(files.entries)[f"E{start:02}.pdf"], self.original
            )
        for start in (True, 0, -1, 10000):
            with self.assertRaises(ValueError):
                self.exchange.publication(
                    Side.CITY, self.pdf, [], first_number=start
                )
        with self.assertRaises(ValueError):
            self.exchange.publication(
                Side.CITY,
                self.pdf,
                [(9999, "A.pdf", self.pin), (10000, "B.png", self.image_pin)],
                first_number=9999,
            )

    def test_wrong_owner_paths_content_and_inventory_fail_closed(self) -> None:
        first = (1, "A.pdf", self.pin)
        for key in (
            "mission.md",
            "private/notes.pdf",
            "../A.pdf",
            "other.pdf",
            "wrong.png",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.exchange.publication(
                    Side.CITY, self.pdf, [(1, key, self.pin)]
                )
        with self.assertRaises(ValueError):
            self.exchange.publication(Side.CLAIMANT, self.pdf, [first])
        for rows in (
            [(True, "A.pdf", self.pin)],
            [(2, "A.pdf", self.pin)],
            [(1, "A.pdf", self.image_pin)],
            [(1, "false.pdf", hashlib.sha256(b"text").hexdigest())],
            [first, (2, "A.pdf", self.pin)],
            [first, (2, "copy.pdf", self.pin)],
            [first, (1, "B.png", self.image_pin)],
            [first, (3, "B.png", self.image_pin)],
        ):
            with self.assertRaises(ValueError):
                self.exchange.publication(Side.CITY, self.pdf, rows)
        for invalid in (b"", self.photo, b"internal"):
            with self.assertRaises(ValueError):
                self.exchange.publication(Side.CITY, invalid, [])


class ExchangeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.city = Bundle.freeze({"mission.txt": b"city-only"})
        self.claimant = Bundle.freeze({"mail.txt": b"client-only"})
        self.petition = Bundle.freeze({"submission.pdf": b"initial"})
        self.exchange = Exchange(
            {Side.CLAIMANT: self.claimant, Side.CITY: self.city},
            historical=frozenset({self.petition.digest()}),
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


class DiagnosticTest(unittest.TestCase):
    def test_refusal_and_generation_deadline_require_a_distinct_signal(
        self,
    ) -> None:
        from valdorne_diagnostics import Attempt, Stage

        for controls, step in (
            ({"refused": True}, Stage.RESERVATION),
            ({"generation_timeout": True}, Stage.GENERATION_TIMEOUT),
            ({"deadline": True}, Stage.PHASE_TIMEOUT),
            ({}, Stage.GENERATION),
        ):
            self.assertEqual(Attempt(indexed=True, **controls).stage(), step)
        with self.assertRaises(ValueError):
            Attempt(refused=True, generation_timeout=True).stage()

    def test_a_pdf_alone_does_not_prove_a_final_state(self) -> None:
        from dataclasses import replace

        from valdorne_diagnostics import Attempt, Stage

        item = Attempt(indexed=True, received=True)
        self.assertEqual(item.stage(), Stage.VALIDATION)
        for key, step in (
            ("validated", Stage.PERSISTENCE),
            ("stored", Stage.PROJECTION),
            ("projected", Stage.COMPILATION),
            ("rendered", Stage.REOPEN),
            ("reread", Stage.TECHNICAL),
        ):
            item = replace(item, **{key: True})
            self.assertEqual(item.stage(), step)
        with self.assertRaises(ValueError):
            replace(item, stored=False).stage()
        with self.assertRaises(ValueError):
            replace(item, refused=True).stage()

    def test_a_mention_is_not_a_receipt_and_a_rejection_needs_proof(
        self,
    ) -> None:
        from valdorne_diagnostics import Issue, Review

        result = Review(
            own=frozenset({"a", "b", "c"}),
            referenced=frozenset({"a", "d"}),
            retained=("a",),
            omitted=("b", "c"),
            observed=frozenset({"b"}),
            proposed=frozenset({"A", "B"}),
            versions=frozenset({"A"}),
        )
        self.assertEqual(result.missing(), frozenset({"a", "c", "d"}))
        self.assertEqual(result.issues(), (Issue.DELIVERY, Issue.AUTHORITY))

    def test_missing_duplicate_unowned_and_inconsistent_decisions(self) -> None:
        from dataclasses import replace

        from valdorne_diagnostics import Issue, Review

        result = Review(
            own=frozenset({"a", "b"}),
            referenced=frozenset({"e"}),
            retained=(),
            omitted=("b", "a"),
            observed=frozenset({"a", "b", "e"}),
            proposed=frozenset(),
            versions=frozenset(),
        )
        self.assertFalse(result.issues())
        for bad in ((), ("a",), ("a", "b", "a"), ("a", "e"), ("a", "c", "b")):
            self.assertIn(
                Issue.INVENTORY, replace(result, omitted=bad).issues()
            )
        self.assertIn(
            Issue.INVENTORY, replace(result, retained=("b",)).issues()
        )


if __name__ == "__main__":
    unittest.main()
