"""A synthetic rendering exchange cannot admit secrets or replay another job."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.e2e.law_document.render_exchange import (
    Receipt,
    check_authorities,
    check_compiled_relief,
    check_relief,
    exchange,
    public_fields,
    without_running_footer,
)


class ExchangeTests(unittest.TestCase):
    def test_compiled_relief_preserves_the_scope_of_each_infinitive(
        self,
    ) -> None:
        source = (
            "Annuler le refus.\n\nEnjoindre un réexamen.\n\nRejeter le surplus."
        )
        expected = "1o) d’annuler le refus. 2o) d’enjoindre un réexamen. 3o) de rejeter le surplus."
        check_compiled_relief(source, expected)
        with self.assertRaises(ValueError):
            check_compiled_relief(
                "Annuler le refus.\n\n", "1o) d’annuler le refus. 2o) de"
            )
        check_compiled_relief("d'annuler le refus.", "1o) d’annuler le refus.")
        for altered in (
            expected.replace("d’enjoindre", "enjoindre"),
            expected.replace("d’enjoindre", "de ne pas enjoindre"),
            expected.replace("d’annuler", "d’annuler partiellement"),
            expected.replace("2o) d’enjoindre un réexamen. ", ""),
            expected + " 4o) de condamner au paiement.",
            expected.replace("réexamen", "retrait"),
        ):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                check_compiled_relief(source, altered)

    def test_tribunal_authority_is_bound_to_the_exact_public_decision(
        self,
    ) -> None:
        token = "||A|TA75-DTA-2300123-20230418|TA Paris||"
        url = "https://opendata.justice-administrative.fr/recherche/shareFile/TA75/DTA_2300123_20230418"
        check_authorities(token, [(1, url)], 1)
        for altered in (
            url + "?dossier",
            url.replace("TA75", "TA76"),
            url.replace("DTA", "ORTA"),
        ):
            with self.assertRaises(ValueError):
                check_authorities(token, [(1, altered)], 1)

    def test_links_match_distinct_sources_and_repeated_occurrences(
        self,
    ) -> None:
        norm = "LEGIARTI000000000001"
        case = "CETATEXT000000000002"
        civil = "JURITEXT000000000003"
        host = "https://www.legifrance.gouv.fr/"
        a = host + "codes/article_lc/" + norm
        b = host + "ceta/id/" + case
        c = host + "juri/id/" + civil
        source = f"||N|{norm}|Article|| ||A|{case}|Arrêt|| ||N|{norm}|Article|| ||A|{civil}|Arrêt||"
        links = [(1, a), (1, b), (1, b), (2, a), (2, c)]
        check_authorities(source, links, 2)
        check_authorities("Texte sans référence.", [], 1)
        for invalid in (
            links[1:],
            links[:-1],
            [(1, a), (2, a), (2, c)],
            [*links, (3, a)],
            [*links, (1, b + "?extra")],
            [*links, (1, b.replace("ceta", "juri"))],
            [*links, (1, c.replace(".gouv.fr", ".gouv.fr.example"))],
        ):
            with (
                self.subTest(annotations=invalid),
                self.assertRaises(ValueError),
            ):
                check_authorities(source, invalid, 2)
        with self.assertRaises(ValueError):
            check_authorities(source.replace("||N|", "||A|"), links, 2)

    def test_numbered_relief_is_compared_to_the_complete_approved_text(
        self,
    ) -> None:
        source = (
            "d’annuler l’acte n° 12-45 ;\n\nde réexaminer sous quinze jours."
        )
        printed = "1 o ) d’annuler l’acte no 12-45; 2°) de réexa- miner sous quinze jours."
        check_relief(source, printed)
        check_relief("de maintenir A-12.", "1º) de maintenir A- 12.")
        check_relief(
            "de viser le 1°) du texte.", "1o) de viser le 1°) du texte."
        )
        for invalid in (
            printed.partition("2°)")[0],
            printed.replace("quinze", "trente"),
            printed.replace("réexa- miner", "rejeter"),
            printed.replace("12-45", "1245"),
            printed.replace("2°)", "1°)"),
            printed.replace("2°)", ""),
            printed + " 3°) de condamner aux frais.",
            "1°) de réexaminer sous quinze jours. 2°) d’annuler l’acte no 12-45;",
            "",
        ):
            with self.subTest(rendered=invalid), self.assertRaises(ValueError):
                check_relief(source, invalid)
        with self.assertRaises(ValueError):
            check_relief("de verser 1000 euros.", "1°) de verser 10- 00 euros.")
        with self.assertRaises(ValueError):
            check_relief("", "")

    def test_relief_can_span_pages_without_hiding_an_extra_item(self) -> None:
        source = "d’annuler.\n\nde réexaminer."
        court = "Tribunal de test"
        footer = "Mémoire en réplique – Tribunal de test 2/4"
        page = "1o) d’annuler.\r\n" + footer
        first = "En-tête.\n" + footer.replace("2/4", "1/4")
        rest = " 2o) de réexaminer."
        check_relief(
            source, without_running_footer(page, court, 2, 4, first) + rest
        )
        for invalid in (
            page + "\nDemande supplémentaire.",
            page.replace("2/4", "3/4"),
            page.replace("de test", "étranger"),
            page.replace(footer, "3o) réclamer des frais.\n" + footer),
            page.replace(footer, "3o) réclamer des frais. " + footer),
        ):
            with self.subTest(page=invalid), self.assertRaises(ValueError):
                check_relief(
                    source,
                    without_running_footer(invalid, court, 2, 4, first) + rest,
                )

    def test_every_requested_item_is_required_even_after_renumbering(
        self,
    ) -> None:
        def printed(rows: list[str]) -> str:
            return " ".join(
                f"{i}o) {item}" for i, item in enumerate(rows, start=1)
            )

        for size in range(1, 17):
            items = [f"Annuler la décision n° {n}." for n in range(size)]
            source = "\n\n".join(items)
            check_relief(source, printed(items))
            for missing in range(size):
                with (
                    self.subTest(size=size, missing=missing),
                    self.assertRaises(ValueError),
                ):
                    check_relief(
                        source, printed(items[:missing] + items[missing + 1 :])
                    )

    def test_caption_names_are_literal_and_preferences_are_server_bound(
        self,
    ) -> None:
        fields = {
            "exhibits": "1. Décision",
            "opponent_names": "Agence & associés",
            "coparty_names": "Client 2",
        }
        self.assertEqual(public_fields(json.dumps(fields).encode()), fields)
        for key in (
            "number_paragraphs",
            "vault_number_paragraphs",
            "vault_party_name",
            "vault_party_address",
        ):
            with self.assertRaises(ValueError):
                public_fields(json.dumps({**fields, key: "true"}).encode())

    def test_match_page_references_within_each_section(self) -> None:
        from tests.e2e.law_document.render_exchange import check_callouts

        source = "0|La pièce (||P|2|3||). La réponse (Ville, pièce n° 2, p. 3)."
        copy = (
            "la pièce (pièce no 2, p. 3). la réponse (ville, pièce n° 2, p. 3)."
        )
        check_callouts(source, copy)
        for missing in (
            "",
            copy.replace("2, p. 3", "2, p. 31", 1),
            copy.split("la réponse")[0],
        ):
            with self.assertRaises(ValueError):
                check_callouts(source, missing)

    def test_named_citation_must_retain_its_page(self) -> None:
        from tests.e2e.law_document.render_exchange import check_callouts

        source = "Le courrier (||I|4|9||) confirme."
        copy = "Le courrier (Pièce n° 4 : Lettre (extrait) (p. 9)) confirme."
        check_callouts(source, copy)
        for missing in ("pièce n° 4, p. 9", copy.replace("9", "8"), ""):
            with self.assertRaises(ValueError):
                check_callouts(source, missing)
        with self.assertRaises(ValueError):
            check_callouts(source + source, copy)

    def test_compact_and_display_references_preserve_counts(self) -> None:
        from tests.e2e.law_document.render_exchange import check_callouts

        source = "Avis (||P|4|-|| ; ||P|7|9||). (Ville, pièce n° 4).||D|8|-||"
        copy = "Avis (pièce no 4 ; pièce no 7, p. 9). (Ville, pièce n° 4). Pièce no 8 : Note"
        check_callouts(source, copy)
        for missing in (
            copy.replace("pièce no 4 ; ", ""),
            copy.replace("pièce no 4", "pièce no 41"),
            copy.replace("Pièce no 8 : Note", "(pièce no 8)"),
            copy.replace("p. 9", "p. 8"),
            copy.replace("pièce no 4 ;", "pièce no 4) ("),
        ):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                check_callouts(source, missing)
        check_callouts("Acte.||D|8|9||", "Acte. Pièce no 8 : Arrêté (p. 9)")
        with self.assertRaises(ValueError):
            check_callouts("Acte.||D|8|9||", "Acte. Pièce no 8 : Arrêté (p. 2)")

    def test_refuse_nonpublic_fields(self) -> None:
        for extra in (
            "tenant_id",
            "actorId",
            "vault_name",
            "credential",
            "confidential_note",
            "risks",
            "opening",
            "against",
            "proof_reviews",
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                public_fields(
                    json.dumps(
                        {"exhibits": "1. Exemple", extra: "invalid"}
                    ).encode()
                )

    def test_explicit_follow_up_without_new_exhibits(self) -> None:
        fields = {
            "nature": "memoire",
            "brief": "replique",
            "body": "Le premier moyen demeure fondé.",
            "facts": "0|La défense a été communiquée.",
            "exhibits": "",
        }
        self.assertEqual(public_fields(json.dumps(fields).encode()), fields)
        for override in (
            {"nature": "requete"},
            {"exhibits": "  "},
            {"body": "Renvoi||P|1|1"},
            {"body": "Constat.||D|1|-||"},
            {"body": "Renvoi (||I|1|2||)."},
            {"facts": "1|Production."},
            {"facts": "0|Justificatif (||P|1|1||)."},
            {"facts": "0|[piece:3]"},
            {"body": "||C|2|3|Extrait sans pièce||"},
            {"body": "[piece:3]"},
            {"vault_name": "secret"},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                public_fields(json.dumps({**fields, **override}).encode())
        del fields["exhibits"]
        with self.assertRaises(ValueError):
            public_fields(json.dumps(fields).encode())

    def test_letters_never_transport_private_instruction_plans(self) -> None:
        for nature in (
            "note-delibere",
            "reponse-mediation",
            "demande-instruction",
            "renouvellement-instruction",
        ):
            fields = {
                "nature": nature,
                "exhibits": "",
                "body": "Le délai doit être vérifié.",
                "relief": ""
                if nature == "note-delibere"
                else "Je sollicite une production.",
            }
            self.assertEqual(public_fields(json.dumps(fields).encode()), fields)
            for key in (
                "initiative",
                "reason",
                "checks",
                "requested_measures",
                "rapporteur_summary",
                "decision",
            ):
                with (
                    self.subTest(nature=nature, key=key),
                    self.assertRaises(ValueError),
                ):
                    public_fields(
                        json.dumps({**fields, key: "Confidentiel"}).encode()
                    )

    def test_brief_number_is_checked_before_transport(self) -> None:
        fields = {
            "exhibits": "1. Exemple",
            "nature": "memoire",
            "brief_number": "4",
        }
        self.assertEqual(public_fields(json.dumps(fields).encode()), fields)
        for number in ("00", "1a", "12345", r"\input{hidden}", "4\n"):
            with self.subTest(number=number), self.assertRaises(ValueError):
                public_fields(
                    json.dumps({**fields, "brief_number": number}).encode()
                )
        with self.assertRaises(ValueError):
            public_fields(json.dumps({**fields, "nature": "requete"}).encode())

    def test_validate_receipt_and_require_fresh_spool(self) -> None:
        for changed in ("request", "document", "none"):
            with (
                self.subTest(changed=changed),
                tempfile.TemporaryDirectory() as work,
            ):
                spool = Path(work)
                fields = {"exhibits": "1. Exemple"}
                content = b"%PDF-control"

                def publish(
                    _: float,
                    spool: Path = spool,
                    changed: str = changed,
                    content: bytes = content,
                ) -> None:
                    request = (spool / "request.json").read_bytes()
                    receipt = Receipt.measure(
                        b"other" if changed == "request" else request, content
                    )
                    (spool / "render.json").write_text(
                        receipt.model_dump_json()
                    )
                    (spool / "requete.pdf").write_bytes(
                        b"%PDF-other" if changed == "document" else content
                    )
                    (spool / "done").touch()

                with patch(
                    "tests.e2e.law_document.render_exchange.time.sleep",
                    side_effect=publish,
                ):
                    if changed == "none":
                        self.assertEqual(exchange(spool, fields), content)
                    else:
                        with self.assertRaisesRegex(ValueError, "Mismatched"):
                            exchange(spool, fields)
                with self.assertRaisesRegex(ValueError, "fresh"):
                    exchange(spool, fields)


if __name__ == "__main__":
    unittest.main()
