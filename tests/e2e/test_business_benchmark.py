"""Presubmit coverage uses independent, disposable mail and never needs a model."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmark_mail import collect_accounts
from evidence_budget import EvidenceBudget
from galadril_plugins.utils.store import MailError
from mail_fixture import LocalAccount


def sample(uid: int) -> bytes:
    return (
        f"From: writer@example.test\r\nTo: reader@example.test\r\n"
        f"Message-ID: <{uid}@example.test>\r\nSubject: Topic {uid}\r\n"
        "Date: Mon, 21 Sep 2026 10:00:00 +0200\r\n\r\nTest\r\n"
    ).encode()


class BenchmarkContracts(unittest.IsolatedAsyncioTestCase):
    def test_persistence_failure_preserves_only_private_citation_checks(
        self,
    ) -> None:
        import json

        from business_submission import preserve_citation_checks

        with TemporaryDirectory() as location:
            output = Path(location)
            path = output / "incomplete-citations.json"
            review: dict[str, object] = {
                "grounds": "private",
                "authority_follow_up": {"q1": ["not_proposed"]},
                "drafting_consultations": [],
                "available_to_writer": ["LEGIARTI000000000001"],
                "used_in_discussion": [],
            }
            with preserve_citation_checks(output, review):
                pass
            self.assertFalse(path.exists())
            with self.assertRaisesRegex(ValueError, "unit failure"):
                with preserve_citation_checks(output, review):
                    raise ValueError("unit failure")
            self.assertEqual(list(output.iterdir()), [path])
            expected = {
                "complete": False,
                "stage": "persistence",
                **{k: v for k, v in review.items() if k != "grounds"},
            }
            self.assertEqual(
                path.read_text(), json.dumps(expected, indent=2) + "\n"
            )

    def test_late_versions_do_not_extend_the_writing_directory(self) -> None:
        from business_references import consultation_delta

        first = ("LEGIARTI000000000001", "a" * 64)
        late = ("CETATEXT000000000002", "b" * 64)
        before = {first[1]: "c" * 64}
        after = {first[1]: "d" * 64, late[1]: "e" * 64}
        self.assertEqual(
            consultation_delta(
                (first,), (first, late, first, late), before, after
            ),
            [
                {
                    "identifier": key,
                    "fingerprint": digest,
                    "source": after[digest],
                    "seen_in_analysis": digest in before,
                    "changed_source": digest in before,
                }
                for key, digest in (late, first, late)
            ],
        )
        self.assertEqual(before, {first[1]: "c" * 64})
        self.assertEqual(consultation_delta((first,), (first,), before, {}), [])
        for catalog, receipts in (
            ((), before),
            ((late, first), after),
            ((first, late), before),
            ((first, late), {late[1]: "invalid"}),
            ((first,), after),
        ):
            with self.assertRaises(ValueError):
                consultation_delta((first,), catalog, before, receipts)

    def test_indexing_dates_does_not_rewrite_the_narrative(self) -> None:
        from business_references import resolve

        events = [
            {"date": "2027-01-03", "sources": ["M01"]},
            {"date": "2026-03-08", "sources": ["D01"]},
            {"date": "2026-03-08", "sources": ["M01"]},
        ]
        data = {
            "events": events,
            "narrative": "D’abord le refus.\nPuis un rappel de la demande.",
            "grounds": [],
            "exhibits": [],
        }
        expanded = resolve(data, ("mail",), ("file",))
        self.assertEqual(expanded["narrative"], data["narrative"])
        self.assertEqual(events[0]["date"], "2027-01-03")
        self.assertEqual(
            expanded["events"],
            [
                {"date": "2026-03-08", "sources": ["file"]},
                {"date": "2026-03-08", "sources": ["mail"]},
                {"date": "2027-01-03", "sources": ["mail"]},
            ],
        )
        for field, value in (("sources", ["D99"]), ("date", "2026-02-31")):
            with self.assertRaises(ValueError):
                resolve(
                    {**data, "events": [{**events[0], field: value}]},
                    ("mail",),
                    ("file",),
                )

    def test_missing_grounding_is_not_a_missing_authority(self) -> None:
        from business_references import research_gap

        self.assertEqual(research_gap(set(), {}), "evidence_not_delivered")
        self.assertEqual(research_gap({"M01"}, {}), "unbound_source")
        self.assertEqual(
            research_gap({"M01"}, {"law": ["D02"]}), "unbound_source"
        )
        self.assertIsNone(research_gap({"M01"}, {"law": ["M01"]}))

    def test_grading_scope_is_bound_before_drafting(self) -> None:
        from score_business import verify_objectives

        rows = [
            {
                "key": "claim",
                "kind": "principal",
                "objective": "Contester la décision de refus.",
            },
            {
                "key": "follow_up",
                "kind": "accessory",
                "objective": "Obtenir un nouvel examen de notre demande avant la manifestation.",
            },
        ]
        verify_objectives(rows)
        for changed in (rows[:1], rows[::-1], [], None):
            with self.assertRaises(ValueError):
                verify_objectives(changed)

    def test_assessment_is_explicit_and_never_uses_an_identifier_as_reason(
        self,
    ) -> None:
        from business_submission import Assessment

        digest = "f" * 64
        event: dict[str, object] = dict(
            date="2026-03-20",
            statement="Une remise est invoquée.",
            kind="notification",
            status="contested",
            rationale="Le reçu ne porte aucune signature.",
            sources=[digest],
            channel="courrier",
            receipt_on="",
        )
        self.assertEqual(Assessment.model_validate(event).status, "contested")
        for patch in (
            {"rationale": digest},
            {"rationale": " D01 "},
            {"rationale": " "},
            {"status": "judicially_found"},
            {"status": "corroborated"},
            {"kind": "letter"},
            {"receipt_on": "2026-02-31"},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                Assessment.model_validate({**event, **patch})
        for key in ("kind", "status", "rationale"):
            with self.assertRaises(ValueError):
                Assessment.model_validate(
                    {k: v for k, v in event.items() if k != key}
                )

    def test_same_document_cannot_create_a_legal_citation(self) -> None:
        from business_submission import Ground, bind_placements

        document = "b" * 64
        first, second = "LEGIARTI000000000121", "CETATEXT000000000322"
        placements = [
            {
                "section": "admissibility",
                "paragraph": 1,
                "authority": first,
                "offset": 20,
            },
            {
                "section": "internal",
                "paragraph": 1,
                "authority": second,
                "offset": 73,
            },
        ]
        shared: dict[str, object] = dict(
            status="serious",
            argument="Critère applicable.",
            objection="Une exception est invoquée.",
            sources=[document],
            against=[],
            conditions="Examen de la date.",
            gap="",
            operance="Le texte s’applique.",
            incidence="Le sens de la décision peut changer.",
            disposition="retain",
        )
        a = Ground.model_validate(
            {**shared, "topic": "admissibility", "point": "admissibility:1"}
        )
        b = Ground.model_validate(
            {**shared, "topic": "merits", "point": "internal:1"}
        )
        c = Ground.model_validate(
            {
                **shared,
                "topic": "procedure",
                "point": "",
                "disposition": "defer",
                "against": [document],
            }
        )
        for ordered in ([a, b, c], [c, b, a], [b, c, a]):
            bound = bind_placements(ordered, placements, {first, second})
            self.assertEqual(
                bound, {"admissibility:1": (first,), "internal:1": (second,)}
            )
        for invalid in ([a, c], [a, a, b], [a, b, b]):
            with self.assertRaises(ValueError):
                bind_placements(invalid, placements, {first, second})
        with self.assertRaises(ValueError):
            bind_placements([a, b], placements, {first})
        for patch in (
            {"point": ""},
            {"disposition": "defer"},
            {"topic": "merits"},
            {"against": ["f" * 64]},
            {"against": [document, document]},
            {"incidence": "  "},
        ):
            with self.assertRaises(ValueError):
                Ground.model_validate({**a.model_dump(), **patch})

    def test_receipt_requires_same_timeline_type_rationale_and_assertions(
        self,
    ) -> None:
        from score_business import verify_timeline

        key = "a" * 64
        search: dict[str, object] = dict(
            messages={"mail": key},
            originals={},
            admitted=[key],
            selected_documents=[],
        )
        event: dict[str, object] = dict(
            statement="Affirmation.",
            date="2026-02-02",
            sources=[key],
            kind="filing",
            status="inferred",
            rationale="Le reçu est indirect.",
            channel="",
            receipt_on="",
        )
        timeline = {
            "description": event["statement"],
            "occurred_on": event["date"],
            "kind": event["kind"],
        }
        fact = {k: event[k] for k in ("statement", "status", "rationale")}

        def data(
            date_fields: dict[str, object],
            fact_fields: dict[str, object],
            file: str = "mail",
        ) -> dict[str, object]:
            return {
                "instances.json": [
                    {
                        "symbol": "TimelineEntry",
                        "body": {
                            "fields": date_fields,
                            "documents": ["mail"],
                            "assertions": [
                                {"field": "description", "document": file}
                            ],
                        },
                    },
                    {
                        "symbol": "FactAssessment",
                        "body": {
                            "fields": fact_fields,
                            "documents": ["mail"],
                            "assertions": [
                                {"field": "statement", "document": file}
                            ],
                        },
                    },
                ]
            }

        verify_timeline(data(timeline, fact), search, [event])
        for mutation in (
            data(timeline, {**fact, "rationale": key}),
            data({**timeline, "kind": "other"}, fact),
            data(timeline, {**fact, "status": "documented"}),
            data(timeline, fact, "foreign"),
        ):
            with self.assertRaises(ValueError):
                verify_timeline(mutation, search, [event])

    def test_attachment_discovery_uses_the_question_window(self) -> None:
        from business_retrieval import select_passages
        from galadril_plugins.contentieux_administratif.litigation.inquiry import (
            attachment_leads,
        )

        questions = tuple(f"topic{i}" for i in range(12))
        known = {f"prior-{q}-{n}": [q] for q in questions for n in range(2)}
        files = {**known, "new": ["topic0 observations"]}
        initial = select_passages(files, "", supplemental=questions)
        self.assertEqual(set(initial), set(known))
        leads = select_passages(
            files,
            "",
            supplemental=questions,
            select_followup=lambda queues: attachment_leads(
                queues, frozenset(known)
            ),
        )
        self.assertEqual(leads, {"new": ["topic0 observations"]})

    def test_followup_selection_spends_slots_on_new_spans(self) -> None:
        from functools import partial

        from business_retrieval import select_passages
        from galadril_plugins.contentieux_administratif.litigation.inquiry import (
            complementary_passages,
            passage_key,
        )

        files = {f"file{i}": ["notice"] for i in range(24)}
        files["file0"].append("notice signed supplement")
        files["new"] = ["notice sent and received"]
        prior = frozenset(passage_key(k, "notice") for k in files if k != "new")
        select = partial(complementary_passages, projected=prior)
        followup = select_passages(
            files, "", supplemental=("notice",), select_followup=select
        )
        self.assertEqual(
            followup,
            {
                "file0": ["notice signed supplement"],
                "new": ["notice sent and received"],
            },
        )
        first = select_passages(files, "notice")
        self.assertEqual(len(first), 12)
        with self.assertRaises(ValueError):
            select_passages(
                files,
                "notice",
                supplemental=("notice",),
                select_followup=select,
            )
        with self.assertRaises(ValueError):
            select_passages(files, "", select_followup=select)

    def test_supplementary_queries_preserve_primary_and_find_distinct_records(
        self,
    ) -> None:
        from business_retrieval import select_passages

        units = {str(i): ["permis accordé"] for i in range(15)}
        units.update(
            registry=["délégation de pouvoirs"], other=["compte bancaire"]
        )
        primary = select_passages(units, "permis")
        selected = select_passages(
            units, "permis", supplemental=("délégation",)
        )
        self.assertIn("registry", selected)
        self.assertNotIn("other", selected)
        self.assertTrue(primary.keys() <= selected.keys())
        self.assertEqual(len(selected), 13)

    def test_later_mail_is_citable_without_changing_the_frozen_ranking(
        self,
    ) -> None:
        from business_references import resolve

        first, later = "e" * 64, "f" * 64
        proposal = {
            "events": [{"sources": ["M02"]}],
            "grounds": [],
            "exhibits": [],
        }
        result = resolve(proposal, (first,), (), additional=(later,))
        self.assertEqual(result["ranking"], [first])
        self.assertEqual(result["events"], [{"sources": [later]}])
        with self.assertRaises(ValueError):
            resolve(proposal, (first,), (), additional=(first,))

    def test_each_submission_section_must_bind_its_official_sources(
        self,
    ) -> None:
        from business_references import cite

        labels = {"LEGIARTI000000000123": "Article 12 du code fictif"}
        self.assertEqual(
            cite("La condition est remplie [[LEGIARTI000000000123]].", labels),
            "La condition est remplie (Article 12 du code fictif).",
        )
        self.assertEqual(
            cite(
                {
                    "body": "La condition est remplie.",
                    "basis": ["LEGIARTI000000000123"],
                },
                labels,
            ),
            "La condition est remplie (Article 12 du code fictif).",
        )
        for value in (
            {"body": "Analyse.", "basis": ["D01"]},
            {"body": "Analyse.", "basis": list[str]()},
            {"body": "Analyse.", "basis": ["LEGIARTI000000000333"]},
            "Aucune référence.",
            "Faute [[LEGIARTI000000000333]].",
            "[[LEGIARTI000000000123]] [[FAUX]]",
        ):
            with self.assertRaises(ValueError):
                cite(value, labels)

    def test_scoped_support_is_bound_to_the_sentence_and_verified_page(
        self,
    ) -> None:
        from business_references import cite, evidence_locators, verify_pages

        labels = {"LEGIARTI000000000123": "art. R. 10 du CJA"}
        self.assertEqual(
            cite(
                {
                    "body": "La règle [a1]. Son application.",
                    "basis": list(labels),
                },
                labels,
            ),
            "La règle (art. R. 10 du CJA). Son application.",
        )
        with self.assertRaises(ValueError):
            cite({"body": "La règle [a2].", "basis": list(labels)}, labels)
        bound = evidence_locators("Le rapport [p2:3].", {"D02": "Rapport"})
        self.assertEqual(bound, "Le rapport [piece:1:3].")
        verify_pages(bound, [{3}])
        named = evidence_locators("Le rapport [p2:3!].", {"D02": "Rapport"})
        self.assertEqual(named, bound)
        with self.assertRaises(ValueError):
            verify_pages(named, [{2}])
        for bad in ("[p2!]", "[p1:3]", "[p2:0]", "[piece:1:3]", "[p2:erreur]"):
            with self.assertRaises(ValueError):
                evidence_locators(bad, {"D02": "Rapport"})
        with self.assertRaises(ValueError):
            verify_pages(bound, [{2}])

    def test_follow_up_exhibits_keep_their_filing_numbers(self) -> None:
        from business_references import evidence_locators, verify_pages

        filed = {"D04": "Plan", "D01": "Lettre"}
        for start in (1, 2, 19, 9998):
            with self.subTest(start=start):
                body = evidence_locators(
                    "[p1:5] [p4:2] [p1]", filed, first_number=start
                )
                self.assertEqual(
                    body,
                    f"[piece:{start + 1}:5] [piece:{start}:2] [piece:{start + 1}]",
                )
                verify_pages(body, [{2}, {5}], first_number=start)
                with self.assertRaises(ValueError):
                    verify_pages(body, [{5}, {2}], first_number=start)
                for outside in (start - 1, start + 2):
                    with self.assertRaises(ValueError):
                        verify_pages(
                            f"[piece:{outside}:5]",
                            [{2}, {5}],
                            first_number=start,
                        )

    def test_invalid_exhibit_ranges_are_rejected(self) -> None:
        from business_references import evidence_locators, verify_pages

        for start in (True, False, -1, 0, 9999, 10000):
            with self.subTest(start=start):
                with self.assertRaises(ValueError):
                    evidence_locators(
                        "", {"D01": "Avis", "D02": "Plan"}, first_number=start
                    )
                with self.assertRaises(ValueError):
                    verify_pages("", [{1}, {2}], first_number=start)

    def test_follow_up_can_retrieve_the_end_of_an_already_seen_message(
        self,
    ) -> None:
        from business_retrieval import followup_mail

        units = {
            "seen": "entête " * 400 + "constat contradictoire du laboratoire",
            "other": "chronologie",
        }
        passages = followup_mail(units, ("laboratoire",))
        self.assertIn("laboratoire", passages["seen"][0])
        self.assertNotIn("other", passages)
        self.assertLessEqual(len(passages["seen"][0]), 800)

    def test_simulation_clock_is_explicit_and_unambiguous(self) -> None:
        from datetime import date

        from valdorne_inputs import reference_day

        line = "Date de référence : 29 février 2024, 17 h (Europe/Paris)."
        self.assertEqual(reference_day(line), date(2024, 2, 29))
        for value in ("", line + "\n" + line, line.replace("2024", "2025")):
            with self.assertRaises(ValueError):
                reference_day(value)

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

    async def test_saved_extraction_requires_exact_authorized_bytes(
        self,
    ) -> None:
        import hashlib
        from unittest.mock import patch

        from business_documents import DocumentIndex, ExtractionCache
        from galadril_scribe.retrieval_contracts import TextUnit
        from galadril_scribe.retrieval_models import PdfParser

        raw = b"independent input"
        unit = TextUnit(ordinal=0, text="example", start=0, end=7, page=1)
        with TemporaryDirectory() as work:
            path = Path(work) / "cache.json"
            with patch.object(
                PdfParser, "parse", return_value=(unit,)
            ) as parse:
                cold = await DocumentIndex.build([], {"one.pdf": raw})
                digest = cold.save(path)
                cache = ExtractionCache.load(path, digest)
                warm = await DocumentIndex.build(
                    [], {"renamed.pdf": raw}, cache=cache
                )
                self.assertEqual(warm.units, cold.units)
                self.assertEqual(warm.reused_files, 1)
                self.assertEqual(warm.ocr_pages, 0)
                with patch(
                    "business_documents._profile", return_value="f" * 64
                ):
                    with self.assertRaises(ValueError):
                        await DocumentIndex.build(
                            [], {"one.pdf": raw}, cache=cache
                        )
                with self.assertRaises(ValueError):
                    await DocumentIndex.build(
                        [], {"one.pdf": b"changed"}, cache=cache
                    )
                with self.assertRaises(ValueError):
                    await DocumentIndex.build([], {"one.png": raw}, cache=cache)
                with self.assertRaises(ValueError):
                    await DocumentIndex.build([], {}, cache=cache)
                parse.assert_awaited_once()
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaises(ValueError):
                ExtractionCache.load(path, digest)
            updated = path.read_bytes().replace(
                cache.profile.encode(), b"0" * 64
            )
            path.write_bytes(updated)
            with self.assertRaises(ValueError):
                ExtractionCache.load(path, hashlib.sha256(updated).hexdigest())

    def test_followup_projection_is_local_to_one_batch(self) -> None:
        from unittest.mock import patch

        from business_documents import DocumentIndex
        from business_retrieval import MailIndex, original_text
        from galadril_plugins.utils.connectors.mime import parse_message

        rows = [
            (str(i), parse_message(sample(i).replace(b"Test", body)))
            for i, body in enumerate((b"orchid", b"invoice", b"clock"), 1)
        ]
        index = MailIndex.create(
            rows, DocumentIndex({}, {name: () for name, _ in rows}, {}, 0, 0)
        )
        questions = ("orchid", "invoice", "orchid")
        expected = tuple(
            index.rank(q, attachments=True, threads=True, limit=6)
            for q in questions
        )
        self.assertNotEqual(expected[0], expected[1])
        with patch(
            "business_retrieval.original_text", wraps=original_text
        ) as read:
            for n in (1, 2):
                ranked = index.rank_many(
                    questions, attachments=True, threads=True, limit=6
                )
                self.assertEqual(ranked, expected)
                self.assertEqual(read.call_count, n * len(rows))
            with self.assertRaises(ValueError):
                index.rank_many(
                    questions * 5, attachments=True, threads=True, limit=6
                )
            self.assertEqual(read.call_count, 2 * len(rows))

    async def test_trial_identity_rechecks_profile_and_inputs(self) -> None:
        from unittest.mock import patch

        from business_documents import DocumentIndex
        from business_retrieval import MailIndex
        from galadril_plugins.utils.connectors.mime import parse_message
        from galadril_scribe.retrieval_contracts import TextUnit
        from galadril_scribe.retrieval_models import PdfParser

        rows = [("one", parse_message(sample(1)))]
        raw = {"source.pdf": b"input"}
        unit = TextUnit(ordinal=0, text="example", start=0, end=7, page=1)
        with patch.object(PdfParser, "parse", return_value=(unit,)):
            documents = await DocumentIndex.build(rows, raw)
        first = MailIndex.create(rows, documents)
        scope = first.trial_scope("tenant", "project", "case", raw)
        self.assertEqual(
            scope, first.trial_scope("tenant", "project", "case", raw)
        )
        self.assertNotEqual(
            scope,
            MailIndex.create(rows, documents).trial_scope(
                "tenant", "project", "case", raw
            ),
        )
        for args in (
            ("other", "project", "case"),
            ("tenant", "other", "case"),
            ("tenant", "project", "other"),
        ):
            self.assertNotEqual(scope, first.trial_scope(*args, raw))
        for data in ({}, {"source.pdf": b"modified"}):
            with self.assertRaises(ValueError):
                first.trial_scope("tenant", "project", "case", data)
        with patch("business_documents._profile", return_value="f" * 64):
            with self.assertRaises(ValueError):
                first.trial_scope("tenant", "project", "case", raw)
        key = documents.library["source.pdf"]
        documents.units[key] = (unit.model_copy(update={"text": "changed"}),)
        self.assertNotEqual(
            scope, first.trial_scope("tenant", "project", "case", raw)
        )
        documents.units[key] = (unit,)
        first.messages.clear()
        self.assertNotEqual(
            scope, first.trial_scope("tenant", "project", "case", raw)
        )

    def test_scoped_mail_search_discovers_distinct_threads(self) -> None:
        from business_documents import DocumentIndex
        from business_retrieval import MailIndex
        from galadril_plugins.utils.connectors.mime import parse_message

        rows = [
            (
                str(i),
                parse_message(
                    (
                        f"From: author{i}@example.test\r\nTo: owner@example.test\r\n"
                        f"Cc: {cc}@example.test\r\n"
                        f"Message-ID: <{i}@example.test>\r\nSubject: {subject}\r\n\r\n{body}"
                    ).encode()
                ),
            )
            for i, (subject, body, cc) in enumerate(
                (
                    ("Juniper copper", "orchid", "shared"),
                    ("Orchid", "copper cobalt diamond", "other"),
                    ("Planning", "schedule", "shared"),
                    ("Cobalt", "diamond", "someone"),
                    ("Contact", "shared@example.test", "distinct"),
                    ("Other", "material", "second"),
                    ("Mail", "unrelated", "third"),
                )
            )
        ]
        index = MailIndex.create(
            rows, DocumentIndex({}, {key: () for key, _ in rows}, {}, 0, 0)
        )
        direct, by_topic, by_cc, *_ = index.messages
        self.assertEqual(
            index.rank("juniper", attachments=False, threads=False, limit=20),
            [direct],
        )
        budget = EvidenceBudget()
        self.assertEqual(
            index.search(
                "juniper", budget, attachments=False, threads=True, limit=20
            ),
            (direct, by_topic, by_cc),
        )
        self.assertEqual(budget.consulted, 3)

    def test_related_mail_uses_only_query_connected_library_text(self) -> None:
        from business_documents import DocumentIndex
        from business_retrieval import MailIndex
        from galadril_plugins.utils.connectors.mime import parse_message
        from galadril_scribe.retrieval_contracts import TextUnit

        def mail(uid: int, body: str) -> bytes:
            return sample(uid).replace(b"Test", body.encode())

        rows = [
            (str(i), parse_message(mail(i, body)))
            for i, body in enumerate(
                (
                    "Orchid greenhouse renovation",
                    "Invoice VX-801 pump replacement",
                    "Invoice ZQ-533 campsite rental",
                    "Payment reminder",
                ),
                1,
            )
        ]

        def index(*texts: str) -> MailIndex:
            units = {
                str(n): (
                    TextUnit(
                        ordinal=0, text=text, start=0, end=len(text), page=1
                    ),
                )
                for n, text in enumerate(texts)
            }
            return MailIndex.create(
                rows,
                DocumentIndex(
                    units,
                    {k: () for k, _ in rows},
                    {k: k for k in units},
                    0,
                    0,
                ),
            )

        query = "Orchid greenhouse"
        cold = index()
        scoped = index(
            "Greenhouse Orchid tender VX-801 pump", "Campsite rental ZQ-533"
        )
        ids = tuple(scoped.messages)
        selected = scoped.search(
            query, EvidenceBudget(), attachments=True, threads=True
        )
        self.assertEqual(selected, ids[:2])
        self.assertEqual(
            cold.rank(query, attachments=True, threads=True, limit=50), [ids[0]]
        )
        self.assertEqual(
            scoped.rank(query, attachments=False, threads=True, limit=50),
            [ids[0]],
        )
        self.assertEqual(
            scoped.rank("copper", attachments=True, threads=True, limit=50), []
        )

    def test_chronology_uses_source_time_and_only_admitted_messages(
        self,
    ) -> None:
        from business_documents import DocumentIndex
        from business_retrieval import MailIndex
        from galadril_plugins.utils.connectors.mime import parse_message

        rows = [
            ("a", parse_message(sample(1))),
            ("b", parse_message(sample(2).replace(b"+0200", b"+0500"))),
            ("c", parse_message(sample(3).replace(b"+0200", b""))),
        ]
        index = MailIndex.create(
            rows, DocumentIndex({}, {key: () for key, _ in rows}, {}, 0, 0)
        )
        order = tuple(index.messages)
        budget = EvidenceBudget()
        budget.admit(order[:2])
        with self.assertRaises(ValueError):
            index.chronology(order, budget)
        budget.admit(order)
        timeline = index.chronology(order, budget)
        self.assertEqual(
            [row["mail"] for row in timeline], ["M02", "M01", "M03"]
        )
        self.assertIsNone(timeline[-1]["utc"])
        self.assertEqual(timeline[0]["utc"], "2026-09-21T05:00:00+00:00")

    def test_replies_do_not_displace_stronger_direct_evidence(self) -> None:
        from business_documents import DocumentIndex
        from business_retrieval import MailIndex
        from galadril_plugins.utils.connectors.mime import parse_message
        from galadril_plugins.utils.models import MailMessage

        rows: list[tuple[str, MailMessage]] = []
        for i, body in enumerate(
            (b"turbine failure overheating", b"turbine", b"turbine", b"turbine")
        ):
            message = parse_message(sample(i).replace(b"Test", body))
            if i:
                message = message.model_copy(update={"thread_id": "shared"})
            rows.append((str(i), message))
        documents = DocumentIndex({}, {key: () for key, _ in rows}, {}, 0, 0)
        index = MailIndex.create(rows, documents)
        expected = next(iter(index.messages))
        for order in (rows, list(reversed(rows))):
            selected = MailIndex.create(order, documents).search(
                "turbine failure overheating",
                EvidenceBudget(),
                attachments=True,
                threads=True,
                limit=2,
            )
            self.assertEqual(selected[0], expected)
            self.assertEqual(len(selected), 2)

    def test_supplemental_passages_link_only_admitted_parent_mail(self) -> None:
        from business_retrieval import attachment_parents, evidence_delivery

        mail = ("first", "second", "third")
        allowed = {
            "old": {"first"},
            "new": {"third", "first", "foreign"},
            "denied": {"foreign"},
        }
        self.assertEqual(
            attachment_parents(mail, allowed, "new"), ("M01", "M03")
        )
        self.assertEqual(attachment_parents(mail, allowed, "denied"), ())
        self.assertEqual(attachment_parents(mail, allowed, "unknown"), ())
        self.assertEqual(attachment_parents(mail[:1], allowed, "new"), ("M01",))
        self.assertEqual(attachment_parents(mail, allowed, "old"), ("M01",))
        self.assertEqual(
            evidence_delivery({"prior": "M01", "doc": "D02"}, {"prior"}, set()),
            {"M01"},
        )
        self.assertEqual(
            evidence_delivery({"prior": "M01", "doc": "D02"}, set(), {"doc"}),
            {"D02"},
        )
        with self.assertRaises(ValueError):
            attachment_parents(mail + mail, allowed, "new")

    def test_receipts_survive_log_rotation_without_trusting_unknown_markers(
        self,
    ) -> None:
        from business_retrieval import evidence_delivery

        markers = {"early": "M01", "late": "D02", "never": "M03"}
        report = evidence_delivery(markers, {"early"}, {"late", "foreign"})
        self.assertEqual(report, {"M01", "D02"})
        self.assertNotIn("M03", report)
        self.assertEqual(evidence_delivery({}, {"early"}, {"late"}), set())

    def test_library_receipts_distinguish_partial_and_private_indexes(
        self,
    ) -> None:
        from business_retrieval import complete_index

        def ready(
            *warnings: str, profile: str | None = None, private: bool = True
        ) -> bool:
            return complete_index(
                {
                    "status": "ready",
                    "profileId": profile,
                    "warnings": list(warnings),
                },
                private=private,
            )

        self.assertFalse(ready("enrichment_pending", profile=None))
        self.assertTrue(ready("pseudonymized_text", profile=None))
        self.assertTrue(ready(private=False))
        with self.assertRaises(ValueError):
            ready(profile=None)
        with self.assertRaises(ValueError):
            ready("pseudonymized_text", profile="live")
        with self.assertRaises(ValueError):
            ready(profile="recording", private=False)
        with self.assertRaises(ValueError):
            ready(profile="live", private=False)

    def test_filing_uses_owner_identity_and_cited_originals_only(self) -> None:
        from business_references import resolve

        mail, first, second = "a" * 64, "b" * 64, "c" * 64
        owner = {
            "claimant": "Association",
            "respondent": "Ville",
            "court": "Tribunal",
            "court_address": "3 rue du Palais",
            "seat": "2 rue du Test",
            "claimant_representative": "sa présidente",
            "respondent_representative": "son maire",
        }
        labels = {first: "scan 009", second: "dossier234"}
        captions = [
            {"source": "D01", "title": "Arrêté de fermeture du 3 janvier 2026"},
            {
                "source": "D02",
                "title": "Lettre de notification de la fermeture",
            },
        ]
        data = {
            "captions": captions,
            "events": [{"sources": ["M01", "D02"]}],
            "grounds": [{"sources": ["D01", "D02"]}],
            "contested": "du refus du 3 janvier 2026 de délivrer le titre",
            "admissibility": "La requête est recevable pour les raisons suivantes.",
            "external": [],
            "internal": [
                {
                    "heading": "Sur la qualification des faits",
                    "body": "L’appréciation doit être examinée au regard des pièces.",
                }
            ],
            "relief": ["d’annuler l’acte", "de rejeter le surplus"],
            "ancillary": "",
        }
        result = resolve(
            data, (mail,), (first, second), owner=owner, titles=labels
        )
        self.assertEqual(
            result["exhibits"],
            [
                {
                    "digest": second,
                    "title": "Lettre de notification de la fermeture",
                },
                {
                    "digest": first,
                    "title": "Arrêté de fermeture du 3 janvier 2026",
                },
            ],
        )
        self.assertEqual(result["court"], owner["court"])
        self.assertEqual(
            result["title"],
            "Annulation du refus du 3 janvier 2026 de délivrer le titre",
        )
        purpose = "Annulation du refus de titre du 3 janvier 2026"
        distinct = resolve(
            {**data, "subject": purpose},
            (mail,),
            (first, second),
            owner=owner,
            titles=labels,
        )
        self.assertEqual(distinct, {**result, "title": purpose})
        standalone = "Décision refusant le renouvellement du titre"
        self.assertEqual(
            resolve(
                {**data, "subject": purpose, "contested": standalone},
                (mail,),
                (first, second),
                owner=owner,
                titles=labels,
            ),
            {**distinct, "contested": standalone},
        )
        for invalid_act in (
            "...",
            "Acte\nObjet",
            "Acte [p1:2]",
            "Acte ||",
            "M01",
        ):
            with self.assertRaises(ValueError):
                resolve(
                    {**data, "subject": purpose, "contested": invalid_act},
                    (mail,),
                    (first, second),
                    owner=owner,
                    titles=labels,
                )
        with self.assertRaises(ValueError):
            resolve(
                {**data, "contested": standalone},
                (mail,),
                (first, second),
                owner=owner,
                titles=labels,
            )
        for invalid_subject in (
            "Requête introductive d’instance",
            "Permettre un nouvel examen avant la rentrée",
            "Mémoire en défense – annulation du refus",
            "",
            None,
            "Annulation",
            "Annulation du refus\nObjet",
            result["title"],
            "d’annuler l’acte",
        ):
            with self.assertRaises(ValueError):
                resolve(
                    {**data, "subject": invalid_subject},
                    (mail,),
                    (first, second),
                    owner=owner,
                    titles=labels,
                )
        self.assertIn("[interne]", str(result["discussion"]))
        self.assertIn(
            "[moyen]Sur la qualification des faits", str(result["discussion"])
        )
        self.assertEqual(
            result["relief"], "d’annuler l’acte ;\n\nde rejeter le surplus."
        )
        self.assertNotIn("[externe]", str(result["discussion"]))
        self.assertNotIn("captions", result)
        missing_address = {
            key: value for key, value in owner.items() if key != "seat"
        }
        projection = resolve(
            data,
            (mail,),
            (first, second),
            owner=missing_address,
            titles=labels,
        )
        self.assertIn("seat", projection)
        self.assertIsNone(projection["seat"])
        with self.assertRaises(ValueError):
            resolve(
                {**data, "seat": "Adresse inventée"},
                (mail,),
                (first, second),
                owner=missing_address,
                titles=labels,
            )
        selection = [
            {
                **row,
                "production": "internal" if row["source"] == "D01" else "file",
                "reason": "Contrôle de cohérence"
                if row["source"] == "D01"
                else "Preuve de la notification",
            }
            for row in captions
        ]
        narrowed = resolve(
            {**data, "captions": selection},
            (mail,),
            (first, second),
            owner=owner,
            titles=labels,
        )
        self.assertEqual(
            narrowed["exhibits"],
            [{"digest": second, "title": captions[1]["title"]}],
        )
        self.assertIn(first, str(narrowed["grounds"]))
        self.assertNotIn(first, str(narrowed["exhibits"]))
        with self.assertRaises(ValueError):
            resolve(
                {
                    **data,
                    "captions": selection,
                    "relief": ["d’annuler le refus [a1]"],
                },
                (mail,),
                (first, second),
                owner=owner,
                titles=labels,
            )
        without_titles = {k: v for k, v in data.items() if k != "captions"}
        with self.assertRaises(ValueError):
            resolve(
                without_titles,
                (mail,),
                (first, second),
                owner=owner,
                titles=labels,
            )
        for malformed in (
            captions[:1],
            captions + captions,
            [
                captions[1],
                {"source": "M01", "title": "Courriel de notification"},
            ],
            [captions[1], {"source": "D03", "title": "Arrêté de fermeture"}],
            [captions[1], {"source": "D01", "title": "scan_1234.pdf"}],
            [
                captions[1],
                {"source": "D01", "title": "Arrêté de fermeture D01"},
            ],
            [
                captions[1],
                {"source": "D01", "title": "Pièce n° 1 – Arrêté de fermeture"},
            ],
        ):
            with self.assertRaises(ValueError):
                resolve(
                    {**data, "captions": malformed},
                    (mail,),
                    (first, second),
                    owner=owner,
                    titles=labels,
                )
        note = "Pièces à vérifier dans les messages M01 et D02."
        review = resolve(
            {**data, "ancillary": note},
            (mail,),
            (first, second),
            owner=owner,
            titles=labels,
        )
        self.assertEqual(review["review_note"], note)
        self.assertNotIn("[accessoires]", str(review["discussion"]))
        self.assertNotIn(note, str(review["discussion"]))
        with self.assertRaises(ValueError):
            resolve(
                {**data, "admissibility": note},
                (mail,),
                (first, second),
                owner=owner,
                titles=labels,
            )
        invalid: tuple[dict[str, object], ...] = (
            {"court": "Autre"},
            {"exhibits": [{"title": "Injected"}]},
            {"admissibility": " "},
            {
                "events": [
                    {
                        "sources": ["M01", "D02"],
                        "statement": "L’intéressée reçoit le courrier (M01, M02).",
                    }
                ]
            },
            {"relief": ["Annulation de la mesure"]},
            {
                "relief": [
                    "d’annuler l’acte",
                    "de mettre à sa charge une somme au titre des frais",
                ]
            },
            {"relief": ["d’annuler l’acte", "d’annuler l’acte."]},
            {"relief": ["de rejeter le surplus"]},
            {"internal": []},
            {"relief": []},
            {"discussion": "autre"},
        )
        for update in invalid:
            with self.assertRaises(ValueError):
                resolve(
                    {**data, **update},
                    (mail,),
                    (first, second),
                    owner=owner,
                    titles=labels,
                )

    def test_mixed_evidence_does_not_inflate_mail_ranking(self) -> None:
        from business_references import resolve
        from business_submission import Submission, close_trial

        key, doc = "a" * 64, "b" * 64
        event = {
            "date": "2026-03-20",
            "statement": "Fact",
            "sources": ["D01", "M01"],
        }
        data = {
            "events": [event],
            "grounds": [{"sources": ["D01"]}],
            "exhibits": [],
        }
        result = resolve(data, (key,), (doc,))
        self.assertEqual(result["ranking"], [key])
        self.assertEqual(result["grounds"], [{"sources": [doc]}])
        self.assertEqual(result["events"], [{**event, "sources": [doc, key]}])
        budget = EvidenceBudget()
        budget.admit([key])
        proposal = Submission.model_validate(
            {"ranking": result["ranking"], "events": result["events"]}
        )
        with self.assertRaises(ValueError):
            close_trial(budget, proposal)
        self.assertEqual(
            close_trial(budget, proposal, documents=(doc,)), (key,)
        )
        for invalid in ("D02", "M02", doc):
            with self.assertRaises(ValueError):
                resolve(
                    {**data, "grounds": [{"sources": [invalid]}]},
                    (key,),
                    (doc,),
                )
        with self.assertRaises(ValueError):
            resolve(data, (key,), (key,))

    def test_only_lexical_selection_can_supply_document_references(
        self,
    ) -> None:
        from business_references import resolve
        from business_retrieval import select_passages

        key, digest = "a" * 64, "b" * 64
        passages = select_passages(
            {"other": ["pineapple"], digest: ["viaduct closure", "coffee"]},
            "viaduct",
        )
        self.assertEqual(passages, {digest: ["viaduct closure"]})
        self.assertEqual(
            select_passages({"file": ["les autres"]}, "les viaducs"), {}
        )
        self.assertEqual(
            select_passages(
                {"file": ["road " * 480 + "viaduct closure"]}, "viaduct"
            ),
            {"file": ["viaduct closure"]},
        )
        result = resolve(
            {
                "events": [{"sources": ["M01"]}],
                "grounds": [],
                "exhibits": [{"digest": "D01"}],
            },
            (key,),
            (digest,),
        )
        self.assertEqual(result["ranking"], [key])
        self.assertEqual(result["events"], [{"sources": [key]}])
        self.assertEqual(result["exhibits"], [{"digest": digest}])
        for bad in (
            {"ranking": [key]},
            {"events": [{"sources": ["M02"]}]},
            {"exhibits": [{"digest": "D02"}]},
        ):
            with self.assertRaises(ValueError):
                resolve(
                    {"events": [], "grounds": [], "exhibits": [], **bad},
                    (key,),
                    (digest,),
                )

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

    def test_page_review_is_limited_to_the_attested_original_and_page(
        self,
    ) -> None:
        from business_documents import DocumentIndex
        from galadril_scribe.retrieval_contracts import TextUnit

        def part(page: int, value: str) -> TextUnit:
            return TextUnit(
                ordinal=0, text=value, start=0, end=len(value), page=page
            )

        index = DocumentIndex(
            {
                "selected": (
                    part(1, "wrong page"),
                    part(2, "First"),
                    part(2, "Second"),
                ),
                "other": (part(2, "not selected"),),
            },
            {},
            {},
            0,
            0,
        )
        self.assertEqual(
            index.page_texts(frozenset({("selected", 2), ("selected", 3)})),
            {("selected", 2): "First\nSecond"},
        )
        self.assertFalse(index.page_texts(frozenset()))

    def test_followup_balances_workers_and_preserves_large_batch_limits(
        self,
    ) -> None:
        from business_documents import projection_batches

        # A greedy 24 KiB split leaves the second worker just the tail.
        rows = [bytes([letter]) * 3000 for letter in range(65, 75)]
        batches = projection_batches(rows, followup=True)
        self.assertEqual(batches, (b"\n".join(rows[:5]), b"\n".join(rows[5:])))
        larger = rows * 2
        batches = projection_batches(larger, followup=True)
        self.assertEqual(len(batches), 3)
        self.assertEqual(b"\n".join(batches), b"\n".join(larger))
        self.assertTrue(all(len(item) <= 24576 for item in batches))

    def test_parallel_batches_balance_whole_records_without_losing_receipts(
        self,
    ) -> None:
        from business_documents import projection_batches

        # The nearest legal split comes after the second full row, including UTF-8 bytes.
        parts = [b"a" * 9000, "é".encode() * 4500, b"c" * 6000, b"d" * 12000]
        self.assertEqual(
            projection_batches(parts),
            (b"\n".join(parts[:2]), b"\n".join(parts[2:])),
        )
        for rows in (
            [],
            [b"x"],
            [b"a" * 19000],
            parts,
            parts * 3,
            [b"x" * 18000] * 3,
        ):
            groups = projection_batches(rows)
            self.assertEqual(b"\n".join(groups), b"\n".join(rows))
            self.assertTrue(all(len(item) <= 24576 for item in groups))
        for bad in (
            [b"bad\nline", b"x" * 18000],
            [b"", b"x" * 17000],
            [b"x" * 65537],
        ):
            with self.assertRaises(ValueError):
                projection_batches(bad)

    def test_private_batches_preserve_message_boundaries_and_byte_limits(
        self,
    ) -> None:
        from business_documents import private_batches

        values = [
            b'{"id":"a"}',
            b'{"id":"b"}',
            "é".encode() * 10000,
            b'{"id":"c"}',
        ]
        self.assertEqual(
            list(private_batches(values)),
            [b"\n".join(values[:2]), values[2], values[3]],
        )
        self.assertEqual(
            list(private_batches(values, target=32768)), [b"\n".join(values)]
        )
        with self.assertRaises(ValueError):
            list(private_batches(values, target=65537))
        with self.assertRaises(ValueError):
            list(private_batches([b""]))
        with self.assertRaises(ValueError):
            list(private_batches([b"z" * 65537]))

    def test_independent_runner_selects_exactly_one_of_three_trials(
        self,
    ) -> None:
        from business_submission import trial_numbers

        self.assertEqual(trial_numbers(None), (1, 2, 3))
        for index in range(1, 4):
            self.assertEqual(trial_numbers(str(index)), (index,))
        for invalid in ("", "0", "4", "01", " 2", "1,3"):
            with self.assertRaises(ValueError):
                trial_numbers(invalid)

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

    def test_unseen_parent_does_not_hide_new_document_lookup_key(self) -> None:
        from business_references import supplemental_keys

        original = {"M01": "mail", "D01": "old"}
        expanded = {**original, "M02": "more", "D02": "new", "D03": "other"}
        self.assertEqual(supplemental_keys(original, expanded), {"D02", "D03"})
        self.assertEqual(supplemental_keys(original, original), set())
        for wrong in (
            {**expanded, "M01": "replaced"},
            {"D01": "old"},
            {**expanded, "D03": "new"},
        ):
            with self.assertRaises(ValueError):
                supplemental_keys(original, wrong)

    def test_writer_gets_only_bounded_opaque_attachment_leads(self) -> None:
        from business_references import attachment_prompt

        self.assertEqual(attachment_prompt({}), "")
        prompt = attachment_prompt({"M01": ["D09", "D12"]})
        self.assertIn("M01", prompt)
        self.assertIn("D12", prompt)
        self.assertIn("document_search", prompt)
        for invalid in (
            {"M01": ["D01", "D01"]},
            {"D01": ["M01"]},
            {"M01": ["nom.pdf"]},
        ):
            with self.assertRaises(ValueError):
                attachment_prompt(invalid)
        with self.assertRaises(ValueError):
            attachment_prompt({"M01": [f"D{i:03}" for i in range(1, 514)]})

    def test_writing_directory_requires_visible_evidence_links(self) -> None:
        from business_references import writing_directory

        aliases = {"M01": "first", "D01": "second", "M02": "unseen"}
        links: dict[str, set[str]] = {
            "active": {"first", "second"},
            "unread": {"unseen"},
            "foreign": {"outside"},
            "empty": set(),
        }
        directory = writing_directory(links, aliases, {"D01", "M01", "M03"})
        self.assertEqual(directory, {"active": ["D01", "M01"]})
        self.assertEqual(writing_directory(links, aliases, set()), {})
        self.assertEqual(links["unread"], {"unseen"})
        with self.assertRaises(ValueError):
            writing_directory(links, {"M01": "first", "M02": "first"}, {"M01"})
        with self.assertRaises(ValueError):
            writing_directory(
                links, {"private-name": "first"}, {"private-name"}
            )

    def test_valdorne_requests_only_the_specialists_for_the_phase(self) -> None:
        from valdorne_inputs import specialist_skills

        research = specialist_skills(writing=False)
        drafting = specialist_skills(writing=True)
        for group in (research, drafting):
            self.assertLessEqual(len(group), 8)
            self.assertEqual(len(group), len(set(group)))
            self.assertIn("contentieux_administratif.skill.fond", group)
            self.assertNotIn(
                "contentieux_administratif.skill.partie-adverse", group
            )
        self.assertIn("contentieux_administratif.skill.normes", research)
        self.assertNotIn("contentieux_administratif.skill.redaction", research)
        self.assertIn("contentieux_administratif.skill.redaction", drafting)
        self.assertNotIn(
            "contentieux_administratif.skill.jurisprudence", drafting
        )

    def test_v2_judge_rejects_mixed_conditions_and_unverified_reference(
        self,
    ) -> None:
        from score_business import (
            MANIFEST_SHA256,
            MISSION_SHA256,
            validate_cohort,
            verified_oracle,
        )

        with TemporaryDirectory() as work:
            archive = Path(work) / "reference.zip"
            archive.write_bytes(b"wrong archive")
            with self.assertRaises(ValueError):
                verified_oracle(archive, 1, 2)
        receipt: dict[str, object] = {
            "mission_sha256": MISSION_SHA256,
            "manifest_sha256": MANIFEST_SHA256,
            "architecture": "single",
            "model": "gpt-test",
            "effort_policy": "test",
            "skills_sha256": "c" * 64,
            "format_sha256": "a" * 64,
            "protocol_sha256": "b" * 64,
            "research_limits": {"requests_per_generation": 12},
        }
        cohort = [dict(receipt, chat=str(i)) for i in range(3)]
        validate_cohort(cohort)
        with self.assertRaises(ValueError):
            validate_cohort(
                [*cohort[:2], {**cohort[2], "researcher": "gpt-other"}]
            )
        validate_cohort([{**r, "researcher": "gpt-other"} for r in cohort])
        for key in (*receipt, "chat"):
            with self.subTest(field=key), self.assertRaises(ValueError):
                validate_cohort([cohort[0], cohort[1], {**cohort[2], key: "0"}])
        with self.assertRaises(ValueError):
            validate_cohort(cohort[:2])
        with self.assertRaises(ValueError):
            validate_cohort(
                [{**r, "manifest_sha256": "0" * 64} for r in cohort]
            )

    def test_mail_handoff_is_measured_independently_of_selection(self) -> None:
        from score_business import Judgments, mail_handoff

        keys = ("a" * 64, "b" * 64, "c" * 64)
        labels = Judgments(set(keys[:2]), {keys[1]}, {})
        self.assertIsNone(mail_handoff({}, keys, labels))
        trace = {
            "retrieved": ["D01", "M01", "M02", "M03"],
            "transmitted": ["M01", "D01", "M03"],
            "exploited": ["M01", "D01"],
        }
        stages = mail_handoff({"evidence": trace}, keys, labels)
        if stages is None:
            self.fail("Missing receipt counts")
        self.assertEqual(stages["retrieved"].critical, 1)
        self.assertEqual(stages["transmitted"].critical, 0)
        self.assertEqual(stages["transmitted"].total, 2)
        self.assertEqual(stages["exploited"].relevant, 1)
        for override in (
            {"retrieved": ["M01"]},
            {"transmitted": ["M04"]},
            {"transmitted": ["M01", "M01", "D01"]},
            {"exploited": ["M02"]},
        ):
            with self.assertRaises(ValueError):
                mail_handoff({"evidence": trace | override}, keys, labels)

    def test_judge_selects_only_the_designated_qrels(self) -> None:
        import hashlib
        import zipfile

        from score_business import Judgments

        with TemporaryDirectory() as work:
            archive = Path(work) / "reference.zip"
            with zipfile.ZipFile(archive, "w") as data:
                data.writestr("other.json", "[]")
                data.writestr(
                    "qrels.json",
                    '{"qrels":[{"message_id":"example","grade":2}]}',
                )
                data.writestr("guide.json", "{}")
            result = Judgments.load(archive, 1, 2)
            self.assertEqual(
                result.relevant, {hashlib.sha256(b"example").hexdigest()}
            )
            self.assertEqual(result.critical, result.relevant)
            with zipfile.ZipFile(archive, "w") as data:
                data.writestr("other.json", '{"qrels":[]}')
            with self.assertRaises(ValueError):
                Judgments.load(archive, 1, 2)

    def test_selection_diagnostic_cannot_claim_a_complete_journey(self) -> None:
        from score_business import Judgments, evaluate_selection

        key, other = "a" * 64, "b" * 64
        labels = Judgments({key, other}, {other}, {})
        receipt = {"ranking": [key], "consulted": 1}
        report = evaluate_selection(receipt, labels)
        self.assertEqual(report["scope"], "mail_selection_only")
        self.assertEqual(report["hits"], 1)
        self.assertEqual(report["critical_hits"], 0)
        self.assertNotIn("ranking", report)
        for invalid in (
            {**receipt, "consulted": 2},
            {**receipt, "consulted": True},
            {**receipt, "journey": True},
            {"ranking": [key, key], "consulted": 2},
        ):
            with self.assertRaises(ValueError):
                evaluate_selection(invalid, labels)

    def test_slow_initial_diagnostics_do_not_qualify(self) -> None:
        from score_business import within_initial_limit

        for duration in (1, 599_999, 600_000):
            self.assertTrue(within_initial_limit(duration))
        for duration in (False, True, None, -1, 0, 600_001, 1_500_000, 20.0):
            self.assertFalse(within_initial_limit(duration))

    def test_judge_requires_the_identical_live_answer(self) -> None:
        import hashlib
        import json

        from score_business import Judgments, evaluate_trial

        key, other = "a" * 64, "b" * 64
        labels = Judgments({key, other}, {other}, {key: "2026-03-20"})
        events = [
            {
                "date": "2026-03-20",
                "statement": "Filing received.",
                "sources": ["M01", "D01"],
            }
        ]
        sample: dict[str, object] = {
            "ranking": [key],
            "events": [{**events[0], "sources": [key, "c" * 64]}],
            "grounds": [],
            "exhibits": [],
        }

        def record(symbol: str, fields: dict[str, str]) -> dict[str, object]:
            return {
                "revision": 1,
                "symbol": symbol,
                "body": {"fields": fields, "documents": ["mail-1", "file-1"]},
            }

        timeline = record(
            "TimelineEntry",
            {"occurred_on": "2026-03-20", "description": "Filing received."},
        )
        fact = record(
            "FactAssessment",
            {
                "statement": "Filing received.",
                "rationale": key + " " + "c" * 64,
            },
        )
        with TemporaryDirectory() as work:
            folder = Path(work)
            raw = json.dumps(
                {
                    "events": events,
                    "grounds": [],
                    "exhibits": [],
                }
            )
            artifacts = {
                "mail.json": [{"mail": "M01", "source_sha256": key}],
                "answer.json": raw,
                "generation.json": {
                    "provider": "openai",
                    "model": "gpt-test",
                    "usage": {"output_tokens": 2},
                    "answer_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                    "chat": "f" * 32,
                },
                "submission.json": sample,
                "search.json": {
                    "admitted": [key],
                    "selected_documents": ["c" * 64],
                    "originals": {"c" * 64: "file-1"},
                    "messages": {"mail-1": key},
                    "consulted": 1,
                    "modes": [],
                },
                "instances.json": [timeline, fact],
                "pleading.json": {"body": "test"},
            }
            for name, value in artifacts.items():
                (folder / name).write_text(json.dumps(value))
            seal: dict[str, object] = {
                "artifacts": {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in folder.iterdir()
                },
                "total_ms": 600000,
                "reopened": True,
                "model_access_revoked": True,
            }
            pdf = b"%PDF-1.7\\n%%EOF"
            (folder / "requete.pdf").write_bytes(pdf)
            seal["pdf_sha256"] = hashlib.sha256(pdf).hexdigest()
            (folder / "journey.json").write_text(json.dumps(seal))
            report = evaluate_trial(folder, labels)
            evidence = (
                "analysis_raw.json",
                "sources_analysis.json",
                "consultations.json",
                "receipt_index.json",
            )
            hashes = {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.glob("*.json")
                if p.name != "journey.json"
            }
            for name in evidence:
                (folder / name).write_bytes(b"{}")
                hashes[name] = hashlib.sha256(b"{}").hexdigest()
                (folder / "journey.json").write_text(
                    json.dumps({**seal, "artifacts": hashes})
                )
                if name != evidence[-1]:
                    with self.assertRaises(ValueError):
                        evaluate_trial(folder, labels)
            self.assertEqual(evaluate_trial(folder, labels), report)
            private = "confidential-review.json"
            review: dict[str, object] = {
                "audience": "owner_only",
                "assessments": sample["events"],
                "risks": sample["grounds"],
                "review_note": None,
            }

            def persist_review(value: dict[str, object]) -> None:
                encoded = json.dumps(value).encode()
                (folder / private).write_bytes(encoded)
                hashes[private] = hashlib.sha256(encoded).hexdigest()
                (folder / "journey.json").write_text(
                    json.dumps({**seal, "artifacts": hashes})
                )

            persist_review(review)
            self.assertEqual(evaluate_trial(folder, labels), report)
            changes: tuple[dict[str, object], ...] = (
                {"audience": "public"},
                {"assessments": []},
                {"risks": [{}]},
                {"review_note": "Unrelated"},
                {"extra": True},
            )
            for change in changes:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    persist_review({**review, **change})
                    evaluate_trial(folder, labels)
            persist_review(review)
            generation = folder / "generation.json"
            original = generation.read_bytes()

            def bind_review(pin: str) -> None:
                encoded = json.dumps(
                    {
                        "provider": "openai",
                        "model": "gpt-test",
                        "usage": {"output_tokens": 2},
                        "answer_sha256": hashlib.sha256(
                            raw.encode()
                        ).hexdigest(),
                        "chat": "f" * 32,
                        "owner_review_sha256": pin,
                    }
                ).encode()
                generation.write_bytes(encoded)
                hashes["generation.json"] = hashlib.sha256(encoded).hexdigest()
                (folder / "journey.json").write_text(
                    json.dumps({**seal, "artifacts": hashes})
                )

            bind_review("0" * 64)
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)
            bind_review(hashes[private])
            self.assertEqual(evaluate_trial(folder, labels), report)
            (folder / "unexpected.json").write_bytes(
                (folder / private).read_bytes()
            )
            hashes["unexpected.json"] = hashes[private]
            persist_review(review)
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)
            (folder / "unexpected.json").unlink()
            del hashes["unexpected.json"]
            del hashes[private]
            (folder / "journey.json").write_text(
                json.dumps({**seal, "artifacts": hashes})
            )
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)
            (folder / private).unlink()
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)
            generation.write_bytes(original)
            hashes["generation.json"] = hashlib.sha256(original).hexdigest()
            (folder / "journey.json").write_text(
                json.dumps({**seal, "artifacts": hashes})
            )
            for name in evidence:
                (folder / name).write_bytes(b"[]")
                with self.assertRaises(ValueError):
                    evaluate_trial(folder, labels)
                (folder / name).write_bytes(b"{}")
            for name in evidence:
                (folder / name).unlink()
            for duration in (600001, 1500000):
                (folder / "journey.json").write_text(
                    json.dumps({**seal, "total_ms": duration})
                )
                self.assertEqual(evaluate_trial(folder, labels), report)
            for duration in (True, 0, -1, 0.5):
                (folder / "journey.json").write_text(
                    json.dumps({**seal, "total_ms": duration})
                )
                with self.assertRaises(ValueError):
                    evaluate_trial(folder, labels)
            (folder / "journey.json").write_text(json.dumps(seal))
            chronology = folder / "mail.json"
            original = chronology.read_bytes()
            chronology.write_text("[]")
            with self.assertRaises(ValueError):
                evaluate_trial(folder, labels)
            chronology.write_bytes(original)
            self.assertEqual(report.scores.recall, 0.5)
            self.assertEqual(report.scores.critical_recall, 0)
            self.assertEqual(report.dated_sources, 1)
            self.assertEqual(report.cited_sources, 2)
            self.assertEqual(report.cited_documents, 1)
            changed: dict[str, object] = {
                "revision": 1,
                "symbol": "TimelineEntry",
                "body": {
                    "fields": {
                        "description": "Filing received.",
                        "occurred_on": "2026-03-20",
                    },
                    "documents": ["foreign-file", "file-1"],
                },
            }

            def reseal(rows: list[dict[str, object]]) -> None:
                current = json.dumps(rows).encode()
                (folder / "instances.json").write_bytes(current)
                seal["artifacts"] = {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in folder.iterdir()
                    if p.suffix == ".json" and p.name != "journey.json"
                }
                (folder / "journey.json").write_text(json.dumps(seal))

            for rows in ([changed, fact], [timeline]):
                reseal(rows)
                with self.assertRaises(ValueError):
                    evaluate_trial(folder, labels)
            reseal([timeline, fact])
            evaluate_trial(folder, labels)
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
