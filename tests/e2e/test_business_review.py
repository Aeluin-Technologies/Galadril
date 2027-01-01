"""Regression tests for the sealed mandate and proposition-level authority ledger."""

import unittest
from itertools import product

from business_references import (
    MandateItem,
    SubmissionPoint,
    dump_mandate,
    parse_mandate,
    public_discussion,
    resolve,
    review_annulment_requests,
    review_decisions,
)

_MANDATE = (
    MandateItem("r1", "principal", "Contester la décision"),
    MandateItem("r2", "subsidiary", "Demander une mesure subsidiaire"),
    MandateItem("r3", "accessory", "Demander les frais justifiés"),
)
_FIRST = "LEGIARTI000000000001"
_SECOND = "CETATEXT000000000002"
_LABELS = {_FIRST: "Article vérifié", _SECOND: "Arrêt vérifié"}
_BODY = "Le critère est double [a2]. Sa portée dépend des faits [a1] [a2]."
_RELIEF = ["d’annuler le refus", "de prononcer la mesure", "de fixer les frais"]


def _decision(index: int, outcome: str, request: str) -> dict[str, str]:
    return {
        "key": _MANDATE[index].key,
        "outcome": outcome,
        "request": request,
        "reason": "Appréciation au jour de la rédaction.",
    }


def _draft() -> dict[str, object]:
    return {
        "events": [{"sources": ["M01"]}],
        "grounds": [{"sources": ["D01"]}],
        "captions": [{"source": "D01", "title": "Lettre de refus"}],
        "contested": "du refus de délivrer le titre",
        "admissibility": {"body": "Le délai court [a1].", "basis": [_FIRST]},
        "external": [],
        "internal": [
            {
                "heading": "Sur le droit applicable",
                "body": _BODY,
                "basis": [_FIRST, _SECOND],
            }
        ],
        "ancillary": [],
        "relief": _RELIEF[:1],
        "decisions": [
            _decision(0, "retain", "1"),
            _decision(1, "dismiss", ""),
            _decision(2, "defer", ""),
        ],
    }


def _resolve(
    proposal: dict[str, object], mandate: tuple[MandateItem, ...] | None
) -> dict[str, object]:
    return resolve(
        proposal,
        ("a" * 64,),
        ("b" * 64,),
        owner={
            "claimant": "Partie requérante",
            "respondent": "Défendeur",
            "court": "Tribunal",
            "court_address": "Adresse du tribunal",
            "claimant_representative": "sa direction",
            "respondent_representative": "son président",
        },
        titles={"b" * 64: "Lettre"},
        labels=_LABELS,
        mandate=mandate,
    )


class MandateReviewTest(unittest.TestCase):
    def test_research_and_drafting_share_the_ordered_owner_objectives(
        self,
    ) -> None:
        import json

        from business_references import mandate_context

        for phase in ("recherche", "rédaction"):
            context = mandate_context("Mission", phase, _MANDATE)
            self.assertTrue(context.startswith("Mission\n\n" + phase))
            payload = context.rsplit("\n", 1)[-1]
            self.assertEqual(
                payload,
                json.dumps(
                    dump_mandate(_MANDATE),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )
        with self.assertRaises(ValueError):
            mandate_context("Mission", "phase", (_MANDATE[1], _MANDATE[1]))

    def test_large_source_catalog_keeps_typed_keys_and_rejects_unknown_ids(
        self,
    ) -> None:
        from business_references import cite, writing_contract

        shape = 'application/json\n{"basis":["official",1,3]}'
        small = {_FIRST: "Article 1", _SECOND: "Décision 2"}
        self.assertIn(
            f"enum:{_SECOND}|{_FIRST}", writing_contract(shape, small)
        )
        large = {f"LEGIARTI{n:012d}": f"Article {n}" for n in range(60)}
        self.assertIn("serial:", writing_contract(shape, large))
        repeated = (
            "application/json\n{"
            + ",".join(f'"section{n}":["official",1,3]' for n in range(8))
            + "}"
        )
        medium = {f"CETATEXT{n:012d}": f"Case {n}" for n in range(15)}
        compact = writing_contract(repeated, medium)
        self.assertEqual(compact.count("serial:CETATEXT:12"), 8)
        self.assertLessEqual(len(compact.partition("\n")[2]), 2000)
        with self.assertRaises(ValueError):
            writing_contract(shape, {"BAD.*": "Invalid"})
        for wrong in ("Article 1", "LEGIARTI000000000100"):
            with self.assertRaisesRegex(ValueError, "Unbound legal reference"):
                cite({"body": "Motif [a1].", "basis": [wrong]}, large)

    def test_follow_up_must_review_every_original_objective(self) -> None:
        proposal = _draft()
        public, internal = review_annulment_requests(proposal, _MANDATE)
        self.assertEqual(public, "d’annuler le refus.")
        self.assertEqual([row["key"] for row in internal], ["r1", "r2", "r3"])
        for change in (
            {"decisions": [_decision(0, "retain", "1")]},
            {"relief": _RELIEF},
            {"mandate": list[dict[str, str]]()},
            {"relief": ["de rejeter la requête"]},
        ):
            with self.assertRaises(ValueError):
                review_annulment_requests({**proposal, **change}, _MANDATE)

    def test_owner_controls_mandate_and_internal_review_stays_private(
        self,
    ) -> None:
        self.assertEqual(parse_mandate(dump_mandate(_MANDATE)), _MANDATE)
        draft = _draft()
        projection = _resolve(draft, _MANDATE)
        self.assertEqual(draft, _draft())
        self.assertNotIn("decisions", projection)
        self.assertNotIn("Appréciation", str(projection))
        legacy = dict(draft)
        del legacy["decisions"]
        self.assertEqual(_resolve(legacy, None), projection)
        for proposal, mandate in (
            (draft, None),
            (legacy, _MANDATE),
            (draft, ()),
            ({**draft, "mandate": dump_mandate(_MANDATE)}, _MANDATE),
        ):
            with self.assertRaises(ValueError):
                _resolve(proposal, mandate)

    def test_ledger_keeps_each_occurrence_at_its_original_offset(self) -> None:
        ledger = review_decisions(_draft(), _MANDATE, _LABELS)
        self.assertEqual(
            ledger["placements"],
            [
                {
                    "section": "admissibility",
                    "paragraph": 1,
                    "authority": _FIRST,
                    "offset": len("Le délai court "),
                },
                {
                    "section": "internal",
                    "paragraph": 1,
                    "authority": _SECOND,
                    "offset": _BODY.index("[a2]"),
                },
                {
                    "section": "internal",
                    "paragraph": 1,
                    "authority": _FIRST,
                    "offset": _BODY.index("[a1]"),
                },
                {
                    "section": "internal",
                    "paragraph": 1,
                    "authority": _SECOND,
                    "offset": _BODY.rindex("[a2]"),
                },
            ],
        )

    def test_all_dispositions_cover_exactly_the_retained_requests(self) -> None:
        for pair in product(("retain", "dismiss", "defer"), repeat=2):
            rows: list[dict[str, str]] = []
            retained: list[str] = []
            for index, outcome in enumerate(("retain", *pair)):
                if outcome == "retain":
                    retained.append(_RELIEF[index])
                rows.append(
                    _decision(
                        index,
                        outcome,
                        str(len(retained)) if outcome == "retain" else "",
                    )
                )
            draft = {**_draft(), "relief": retained, "decisions": rows}
            ledger = review_decisions(draft, _MANDATE, _LABELS)
            self.assertEqual(
                ledger["decisions"],
                [
                    {**item, **row}
                    for item, row in zip(
                        dump_mandate(_MANDATE), rows, strict=True
                    )
                ],
            )
            for index, row in enumerate(rows):
                for invalid in (
                    rows[:index] + rows[index + 1 :],
                    rows + [row],
                    [
                        *rows[:index],
                        {**row, "request": "" if row["request"] else "1"},
                        *rows[index + 1 :],
                    ],
                ):
                    with self.assertRaises(ValueError):
                        _resolve({**draft, "decisions": invalid}, _MANDATE)

    def test_rejects_spurious_requests_rebinding_and_silent_omissions(
        self,
    ) -> None:
        for change in (
            {"reason": "   "},
            {"reason": "\u200b"},
            {"reason": "x" * 513},
            {"reason": "f" * 64},
            {"reason": "D02"},
            {"request": True},
            {"request": 1},
            {"request": "01"},
            {"request": "2"},
            {"key": "other"},
            {"key": "r3"},
            {"outcome": "ignore"},
            {"objective": "Nouvel objectif"},
        ):
            with self.assertRaises(ValueError):
                _resolve(
                    {
                        **_draft(),
                        "decisions": [
                            {**_decision(0, "retain", "1"), **change},
                            _decision(1, "dismiss", ""),
                            _decision(2, "defer", ""),
                        ],
                    },
                    _MANDATE,
                )
        with self.assertRaises(ValueError):
            _resolve({**_draft(), "relief": _RELIEF}, _MANDATE)
        for body in (
            "Aucune ancre.",
            "Référence [a2].",
            "[a1]",
            "Forme [a01].",
        ):
            point = {"body": body, "basis": [_FIRST]}
            with self.assertRaises(ValueError):
                _resolve({**_draft(), "admissibility": point}, _MANDATE)
        with self.assertRaises(ValueError):
            review_decisions(
                _draft(), _MANDATE, {_FIRST: "Seul texte disponible"}
            )

    def test_counterevidence_must_be_a_unique_subset_of_ground_sources(
        self,
    ) -> None:
        def resolve_objection(against: object) -> object:
            ground = {"sources": ["D01"], "against": against}
            return _resolve({**_draft(), "grounds": [ground]}, _MANDATE)[
                "grounds"
            ]

        self.assertEqual(
            resolve_objection(["D01"]),
            [{"sources": ["b" * 64], "against": ["b" * 64]}],
        )
        for bad in (None, "D01", ["D01", "D01"], ["M01"], ["D02"], [False]):
            with self.assertRaises(ValueError):
                resolve_objection(bad)

    def test_unresolved_objectives_cannot_disappear_in_the_projection(
        self,
    ) -> None:
        ledger = review_decisions(_draft(), _MANDATE, _LABELS)
        self.assertEqual(ledger["unresolved_objectives"], ["r2", "r3"])
        for request in ("", " ", "2", "1"):
            with self.assertRaises(ValueError):
                review_decisions(
                    {
                        **_draft(),
                        "decisions": [
                            _decision(0, "retain", "1"),
                            _decision(1, "retain", request),
                            _decision(2, "dismiss", ""),
                        ],
                    },
                    _MANDATE,
                    _LABELS,
                )

    def test_rejects_ambiguous_mandate(self) -> None:
        item = dump_mandate(_MANDATE)[0]
        for value in (
            None,
            dict[str, object](),
            list[object](),
            [item, item],
            [item] * 13,
            [{**item, "kind": "other"}],
            [{**item, "key": ""}],
            [{**item, "objective": None}],
            [{**item, "extra": True}],
        ):
            with self.assertRaises(ValueError):
                parse_mandate(value)


class ResponseProjectionTests(unittest.TestCase):
    def test_only_anchored_authorities_survive_paragraph_breaks(self) -> None:
        point = SubmissionPoint(
            "answer",
            "Sur le délai",
            "La règle est précise.[a1]\r\nCertes, le pli a été envoyé.\n\nLa réception reste à prouver.",
            (_FIRST,),
        )
        output = public_discussion((point,), _LABELS)
        self.assertIn(
            "La règle est précise (" + _LABELS[_FIRST] + ").\n\nCertes,",
            output.body,
        )
        self.assertEqual(len(output.body.split("\n\n")), 4)
        with self.assertRaises(ValueError):
            public_discussion(
                (
                    SubmissionPoint(
                        "answer",
                        "Sur le délai",
                        "Aucune articulation.",
                        (_FIRST,),
                    ),
                ),
                _LABELS,
            )

    def test_internal_review_has_no_public_body_or_authorities(self) -> None:
        reply = SubmissionPoint(
            "answer", "Sur le rejet", "La preuve manque [a1].", (_FIRST,)
        )
        private = SubmissionPoint(
            "internal", "Sur la réserve", "Vérifier le risque [a1].", (_SECOND,)
        )
        concession = SubmissionPoint(
            "support",
            "Sur la portée",
            "La date est admise. La remise reste contestée.",
            (),
        )
        for order in ((reply, private), (private, reply)):
            output = public_discussion((*order, concession), _LABELS)
            self.assertEqual(output.authorities, (_FIRST,))
            self.assertNotIn(_SECOND, output.body)
            self.assertNotIn("réserve", output.body)
            self.assertNotIn("risque", output.body)
            self.assertIn("La date est admise", output.body)
            self.assertIn("La preuve manque", output.body)

    def test_internal_citation_cannot_supply_a_public_source(self) -> None:
        reply = SubmissionPoint(
            "answer", "Sur le point décisif", "Une réponse seule.", ()
        )
        private = SubmissionPoint(
            "internal", "Sur la réserve", "Analyse interne [a1].", (_SECOND,)
        )
        with self.assertRaises(ValueError):
            public_discussion((reply, private), _LABELS)
        with self.assertRaises(ValueError):
            public_discussion((private,), _LABELS)

    def test_requires_an_explicit_audience_and_distinct_prose(self) -> None:
        reply = SubmissionPoint(
            "answer", "Sur le refus", "Une réponse [a1].", (_FIRST,)
        )
        for use in ("", "hidden", "support", "internal"):
            extra = SubmissionPoint(
                use, "Sur un point", "Une  réponse [a1].", (_FIRST,)
            )
            with self.assertRaises(ValueError):
                public_discussion((reply, extra), _LABELS)


if __name__ == "__main__":
    unittest.main()


class AuthoredTextTest(unittest.TestCase):
    def test_authored_facts_and_internal_choices_are_never_inferred(
        self,
    ) -> None:
        from business_references import authored_parts

        source = _draft()
        source["narrative"] = "Les faits [p1:1]."
        source["captions"] = [
            dict(
                source="D01",
                title="Lettre de refus",
                production="file",
                reason="Fixer la date du refus",
            )
        ]
        result = authored_parts(source)
        self.assertEqual(result["narrative"], source["narrative"])
        self.assertEqual(len(result["arguments"]), 2)
        self.assertEqual(result["arguments"][1]["body"], _BODY)
        self.assertEqual(result["choices"], source["captions"])
        with self.assertRaises(ValueError):
            authored_parts({**source, "narrative": "Fait non sourcé."})
