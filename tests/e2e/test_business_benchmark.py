"""Presubmit coverage uses independent, disposable mail and never needs a model."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmark_mail import collect_accounts
from evidence_budget import EvidenceBudget
from galadril_plugins.utils.store import MailError

from plugins.tests.mail_fixture import LocalAccount


def sample(uid: int) -> bytes:
    return (
        f"From: writer@example.test\r\nTo: reader@example.test\r\n"
        f"Message-ID: <{uid}@example.test>\r\nSubject: Topic {uid}\r\n"
        "Date: Mon, 21 Sep 2026 10:00:00 +0200\r\n\r\nTest\r\n"
    ).encode()


class BenchmarkContracts(unittest.IsolatedAsyncioTestCase):
    async def test_paged_sync_sent_replay_and_cross_tenant_denial(self) -> None:
        with TemporaryDirectory() as work:
            alice = LocalAccount(
                "alice@example.test",
                {"INBOX": tuple(map(sample, range(55))), "Sent": (sample(70),)},
            )
            bob = LocalAccount("bob@example.test", {"INBOX": (sample(90),)})
            session = await collect_accounts(Path(work), alice, bob)
            self.assertEqual(session.counts, (56, 1))
            self.assertEqual(session.replayed, (0, 0))
            self.assertEqual(session.refusals, 4)
            self.assertEqual(len(session.primary.messages(query="Topic")), 56)
            with self.assertRaises(MailError):
                session.primary.store.messages(
                    session.primary.owner, session.other_id
                )

    def test_library_receipts_distinguish_partial_and_private_indexes(
        self,
    ) -> None:
        from business_retrieval import complete_index

        def ready(
            *warnings: str, profile: str | None = "live", private: bool = True
        ) -> bool:
            return complete_index(
                {
                    "status": "ready",
                    "profileId": profile,
                    "warnings": list(warnings),
                },
                expected_space="live" if private else None,
                private=private,
            )

        self.assertFalse(ready("enrichment_pending", profile=None))
        self.assertTrue(ready("pseudonymized_text"))
        self.assertTrue(ready(profile=None, private=False))
        with self.assertRaises(ValueError):
            ready()
        with self.assertRaises(ValueError):
            ready("pseudonymized_text", profile="recording")
        with self.assertRaises(ValueError):
            ready("pseudonymized_text", profile=None)

    def test_quote_boundaries_and_metric_denominators(self) -> None:
        from business_metrics import score
        from business_retrieval import original_text

        self.assertEqual(
            original_text("Answer\n> old\n>> nested\nNext"), "Answer\nNext"
        )
        self.assertEqual(
            original_text("Reply\nOn Monday, A wrote:\nold"), "Reply"
        )
        self.assertEqual(
            original_text("Réponse\nLe mardi, B a écrit :\nancien"), "Réponse"
        )
        self.assertEqual(
            original_text(
                "Réponse\n----- Le 12 mai, B a écrit : -----\n> cité"
            ),
            "Réponse",
        )
        self.assertEqual(
            original_text("Reply\n----- Original Message -----\nquoted"),
            "Reply",
        )
        result = score(("m1", "m3", "m2"), {"m1", "m2", "m4", "m5"}, {"m4"})
        self.assertEqual(result.recall, 0.5)
        self.assertAlmostEqual(result.precision, 2 / 3)
        self.assertAlmostEqual(result.f1, 4 / 7)
        self.assertAlmostEqual(result.average_precision, (1 + 2 / 3) / 4)
        self.assertEqual(result.critical_recall, 0)
        self.assertFalse(result.passed)
        with self.assertRaises(ValueError):
            score(("m", "m"), {"m"}, set())

    def test_only_live_results_can_close_a_trial(self) -> None:
        from business_submission import Event, Submission, close_trial

        key, other = "a" * 64, "b" * 64
        budget = EvidenceBudget()
        budget.admit([key])
        with self.assertRaises(ValueError):
            close_trial(
                budget,
                Submission(
                    ranking=[other],
                    events=[
                        Event(
                            date="2026-03-20", statement="Fact", sources=[other]
                        )
                    ],
                ),
            )
        with self.assertRaises(ValueError):
            close_trial(
                budget,
                Submission(
                    ranking=[key],
                    events=[
                        Event(
                            date="2026-03-20", statement="Fact", sources=[other]
                        )
                    ],
                ),
            )
        result = close_trial(
            budget,
            Submission(
                ranking=[key],
                events=[
                    Event(date="2026-03-20", statement="Fact", sources=[key])
                ],
            ),
        )
        self.assertEqual(result, (key,))
        with self.assertRaises(ValueError):
            budget.admit([key])

    def test_e2e_does_not_consume_a_reviewer_packet(self) -> None:
        from business_submission import Submission, model_output

        for rejected in (
            '{"review":[]}',
            "[]",
            '{"ranking":["guess"],"events":[]}',
            "unstructured",
        ):
            with self.assertRaises(ValueError):
                model_output(rejected)
        with self.assertRaises(ValueError):
            Submission.model_validate_json(
                '{"ranking":[],"events":[],"grade":1}'
            )

    def test_judge_requires_the_identical_live_answer(self) -> None:
        import hashlib
        import json

        from score_business import Judgments, evaluate_trial

        key, other = "a" * 64, "b" * 64
        labels = Judgments({key, other}, {other}, {key: "2026-03-20"})
        sample = {
            "ranking": [key],
            "events": [{"date": "2026-03-20", "sources": [key]}],
        }
        with TemporaryDirectory() as work:
            folder = Path(work)
            raw = json.dumps(sample)
            artifacts = {
                "answer.json": raw,
                "generation.json": {
                    "model": "local",
                    "usage": {"tokens_predicted_total": 2},
                    "answer_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                    "chat": "f" * 32,
                },
                "submission.json": sample,
                "search.json": {"admitted": [key], "consulted": 1, "modes": []},
                "instances.json": [{"revision": 1}],
                "pleading.json": {"body": "test"},
            }
            for name, value in artifacts.items():
                (folder / name).write_text(json.dumps(value))
            seal: dict[str, object] = {
                "artifacts": {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in folder.iterdir()
                },
                "reopened": True,
                "model_access_revoked": True,
            }
            pdf = b"%PDF-1.7\\n%%EOF"
            (folder / "requete.pdf").write_bytes(pdf)
            seal["pdf_sha256"] = hashlib.sha256(pdf).hexdigest()
            (folder / "journey.json").write_text(json.dumps(seal))
            report = evaluate_trial(folder, labels)
            self.assertEqual(report.scores.recall, 0.5)
            self.assertEqual(report.scores.critical_recall, 0)
            self.assertEqual(report.dated_sources, 1)
            (folder / "requete.pdf").write_bytes(pdf + b"changed")
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)
            (folder / "requete.pdf").write_bytes(pdf)
            (folder / "submission.json").write_text(
                json.dumps({"ranking": [other]})
            )
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)

    def test_budget_is_charged_before_disclosure_and_ranking_is_closed(
        self,
    ) -> None:
        budget = EvidenceBudget()
        ids = [f"mail-{n}" for n in range(121)]
        self.assertEqual(budget.admit(ids[:100]), tuple(ids[:100]))
        self.assertEqual(budget.admit(ids[99:]), tuple(ids[99:120]))
        self.assertEqual(budget.consulted, 120)
        with self.assertRaises(ValueError):
            budget.select(ids[:51])
        with self.assertRaises(ValueError):
            budget.select([ids[-1]])
        with self.assertRaises(ValueError):
            budget.select([ids[0], ids[0]])
        self.assertEqual(budget.select(ids[:50]), tuple(ids[:50]))
        with self.assertRaises(ValueError):
            budget.admit([ids[0]])


if __name__ == "__main__":
    unittest.main()
