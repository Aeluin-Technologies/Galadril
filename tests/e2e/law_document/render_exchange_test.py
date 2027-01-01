"""A synthetic rendering exchange cannot admit secrets or replay another job."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.e2e.law_document.render_exchange import (
    Receipt,
    exchange,
    public_fields,
)


class ExchangeTests(unittest.TestCase):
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
