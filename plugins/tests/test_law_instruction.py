"""Pin source attribution and review boundaries with synthetic legal fixtures."""

import unittest
from datetime import date
from importlib.resources import files
from typing import Literal
from uuid import uuid4

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_runtime.registry import (
    PluginExecutionError,
    PluginRegistry,
)
from galadril_plugin_sdk import PluginManifest, PluginScope
from galadril_plugins.recours_contentieux_administratif.litigation.dossier import (
    Dossier,
)
from galadril_plugins.recours_contentieux_administratif.litigation.instruction import (
    Decomposition,
    Ground,
    IncidenceCheck,
)
from galadril_plugins.recours_contentieux_administratif.litigation.writings import (
    render_filing,
)
from pydantic import JsonValue, ValidationError


class InstructionTest(unittest.TestCase):
    def test_invalid_analysis_reports_only_controlled_paths(self) -> None:
        from galadril_plugins.recours_contentieux_administratif.litigation.inquiry import (
            Inquiry,
        )

        with self.assertRaisesRegex(
            ValueError, "issues.topic:literal_error"
        ) as raised:
            Inquiry.parse_response(
                '{"issues":[{"topic":"private-secret"}],"versions":[]}'
            )
        self.assertNotIn("private-secret", str(raised.exception))

    def test_inquiry_requires_delivery_contradictions_and_dated_authorities(
        self,
    ) -> None:
        import json

        from galadril_plugins.recours_contentieux_administratif.litigation.inquiry import (
            Inquiry,
        )

        authority = {
            "identifier": "LEGIARTI000000000123",
            "label": "Article 12",
            "start": "2022-01-01",
            "end": "2028-01-01",
        }
        from galadril_plugins.recours_contentieux_administratif.research.piste_references import (
            OfficialVersion,
        )

        exact = OfficialVersion.model_validate(authority)
        for subject in ("retrait de bourse", "mutation individuelle"):
            issue = {
                "topic": "admissibility",
                "rule": subject,
                "conditions": "Portée de la demande",
                "on": "2024-01-01",
                "support": ["D01"],
                "against": ["M01"],
                "objection": "Contestation sérieuse",
                "gap": "Date de réception",
                "authorities": [authority["identifier"]],
            }
            data = {
                "issues": [
                    issue,
                    {**issue, "topic": "venue"},
                    {**issue, "topic": "power"},
                    {**issue, "topic": "merits"},
                ],
                "versions": [authority],
            }
            plan = Inquiry.model_validate_json(json.dumps(data))
            draft = plan.model_copy(update={"versions": []})
            self.assertEqual(draft.bind_consultations([exact]), plan)
            missing = draft.bind_consultations([])
            self.assertFalse(missing.versions)
            self.assertFalse(missing.issues[0].authorities)
            self.assertTrue(missing.issues[0].gap)
            hashes = {plan.versions[0].fingerprint(): "a" * 64}
            plan.validate_record({"D01", "M01"}, hashes, date(2024, 2, 1))
            mixed = draft.issues[0].model_copy(
                update={"support": ["D01", "D01", "M01"]}
            )
            canonical = draft.model_copy(
                update={"issues": [mixed, *draft.issues[1:]]}
            ).bind_consultations([exact])
            canonical.validate_record({"D01", "M01"}, hashes, date(2024, 2, 1))
            partial = canonical.defer_unseen({"D01"})
            self.assertEqual(partial.evidence(), {"D01"})
            self.assertIn("M01", partial.issues[0].gap)
            partial.validate_record({"D01"}, hashes, date(2024, 2, 1))
            self.assertEqual(canonical.issues[0].both, ["M01"])
            self.assertEqual(canonical.issues[0].support, ["D01"])
            self.assertFalse(canonical.issues[0].against)
            with self.assertRaisesRegex(ValueError, "evidence_not_delivered"):
                canonical.validate_record({"D01"}, hashes, date(2024, 2, 1))
            invalid_cases: tuple[tuple[dict[str, JsonValue], str], ...] = (
                ({"support": ["D02"]}, "evidence_not_delivered"),
                ({"on": "2026-03-01"}, "future_assessment"),
                ({"support": ["M01"]}, "duplicate_evidence"),
                ({"authorities": ["private-secret"]}, "unknown_version"),
                ({"gap": "", "authorities": []}, "unmarked_gap"),
                ({"on": "2020-03-01"}, "inapplicable_version"),
            )
            for invalid, reason in invalid_cases:
                changed = Inquiry.model_validate_json(
                    json.dumps(
                        {
                            **data,
                            "issues": [
                                {**issue, **invalid},
                                {**issue, "topic": "venue"},
                                {**issue, "topic": "power"},
                                {**issue, "topic": "merits"},
                            ],
                        }
                    )
                )
                with self.assertRaisesRegex(ValueError, "^" + reason + "$"):
                    changed.validate_record(
                        {"D01", "M01"}, hashes, date(2024, 2, 1)
                    )
            for delivered, consulted, day in (
                ({"D01"}, hashes, date(2024, 2, 1)),
                ({"D01", "M01"}, {}, date(2024, 2, 1)),
                ({"D01", "M01"}, hashes, date(2023, 1, 1)),
            ):
                with self.assertRaises(ValueError):
                    plan.validate_record(delivered, consulted, day)
            with self.assertRaises(ValueError):
                Inquiry.model_validate_json(
                    json.dumps({**data, "issues": [issue]})
                ).validate_record({"D01", "M01"}, hashes, date(2024, 2, 1))

    def test_official_version_receipt_excludes_search_results_and_wrong_ids(
        self,
    ) -> None:
        import hashlib
        import json

        from galadril_plugins.recours_contentieux_administratif.research.piste_references import (
            official_version,
        )

        key = "LEGIARTI000000000123"
        article: dict[str, JsonValue] = {
            "id": key,
            "num": "R101",
            "dateDebut": "2021-01-01",
            "dateFin": "2023-01-01",
            "texte": "Règle applicable aux aides.",
        }
        data: dict[str, JsonValue] = {"article": article}
        raw: dict[str, JsonValue] = {
            "provider": "legifrance",
            "operation": "consult",
            "id": key,
            "data": data,
            "sha256": hashlib.sha256(
                json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest(),
        }
        receipt = official_version(raw)
        self.assertIsNotNone(receipt)
        if receipt is not None:
            self.assertTrue(receipt.applies(date(2022, 1, 1)))
            self.assertFalse(receipt.applies(date(2023, 1, 1)))
        for patch in (
            {"operation": "search"},
            {"id": "LEGIARTI000000000456"},
            {"sha256": "0" * 64},
        ):
            self.assertIsNone(official_version({**raw, **patch}))

    def test_decomposition_preserves_original_passages_and_valid_dependencies(
        self,
    ) -> None:
        ground = Ground(
            id="m1",
            question="La compétence est-elle établie ?",
            cause="legalite_externe",
            branches=("incompetence",),
            passages=("L'auteur n'avait pas délégation.",),
            evidence=(0,),
        )
        result = Decomposition(grounds=(ground,))
        dependent = ground.model_copy(
            update={"id": "m2", "depends_on": ("m1",)}
        )
        independent = ground.model_copy(update={"id": "m3"})
        self.assertEqual(
            [
                [item.id for item in layer]
                for layer in Decomposition(
                    grounds=(dependent, ground, independent)
                ).layers()
            ],
            [["m1", "m3"], ["m2"]],
        )
        result.verify_source("L'auteur n'avait pas délégation.", 1)
        with self.assertRaises(ValueError):
            result.verify_source("Autre contenu.", 1)
        with self.assertRaises(ValueError):
            result.verify_source("L'auteur n'avait pas délégation.", 0)
        with self.assertRaises(ValidationError):
            Decomposition(
                grounds=(
                    ground.model_copy(update={"depends_on": ("missing",)}),
                )
            )

    def test_danthony_does_not_apply_to_competence_or_unverified_premises(
        self,
    ) -> None:
        for nature in ("competence", "fond", "procedure_juridictionnelle"):
            with self.assertRaises(ValidationError):
                IncidenceCheck(
                    mechanism="danthony",
                    vice=nature,
                    scope_verified=True,
                    premise_refs=("piece1:p2",),
                )
        with self.assertRaises(ValidationError):
            IncidenceCheck(
                mechanism="danthony",
                vice="procedure_administrative",
                scope_verified=False,
                premise_refs=(),
            )
        check = IncidenceCheck(
            mechanism="danthony",
            vice="procedure_administrative",
            scope_verified=True,
            premise_refs=("piece1:p2",),
        )
        self.assertEqual(check.status, "human_review_required")
        category_mismatches: tuple[
            tuple[
                Literal["el_bahi", "hallal"], Literal["base_legale", "motif"]
            ],
            ...,
        ] = (("el_bahi", "motif"), ("hallal", "base_legale"))
        for mechanism, vice in category_mismatches:
            with (
                self.subTest(mechanism=mechanism),
                self.assertRaises(ValidationError),
            ):
                IncidenceCheck(
                    mechanism=mechanism,
                    vice=vice,
                    scope_verified=True,
                    premise_refs=("piece1:p2",),
                )
        applicable_categories: tuple[
            tuple[
                Literal["el_bahi", "hallal"], Literal["base_legale", "motif"]
            ],
            ...,
        ] = (("el_bahi", "base_legale"), ("hallal", "motif"))
        for mechanism, vice in applicable_categories:
            self.assertEqual(
                IncidenceCheck(
                    mechanism=mechanism,
                    vice=vice,
                    scope_verified=True,
                    premise_refs=("piece1:p2",),
                ).status,
                "human_review_required",
            )


def _proceeding(
    identifier: str, regime: str, **fields: JsonValue
) -> dict[str, JsonValue]:
    return {
        "id": identifier,
        "regime": regime,
        "court": "Tribunal de référence",
        "defendant_ids": ["administration"],
        "claimant_ids": ["claimant"],
        **fields,
    }


def _dossier(**fields: JsonValue) -> dict[str, JsonValue]:
    return {
        "id": "dossier",
        "parties": [
            {"id": "administration", "name": "Administration publique"},
            {"id": "claimant", "name": "PRIVATE_CLAIMANT"},
        ],
        "proceedings": [
            _proceeding("merits", "fond"),
            _proceeding("urgent", "refere_suspension"),
        ],
        "petition": {
            "id": "petition",
            "proceeding_id": "merits",
            "filed_on": "2026-01-03",
            "subject": " Décision contestée ",
            "facts": "Faits de la fixture.",
            "discussion": "Raisons de la contestation.",
            "relief": "Annulation.",
            "exhibit_ids": ["notice"],
        },
        "briefs": [
            {
                "id": "brief",
                "proceeding_id": "merits",
                "kind": "replique",
                "body": "Mémoire de réponse.",
                "responds_to": "petition",
            },
        ],
        "exhibits": [
            {
                "id": "notice",
                "title": "Notification reçue",
                "source_ref": "one",
            },
            {"id": "internal", "title": "UNCITED_EXHIBIT", "source_ref": "two"},
        ],
        "events": [
            {
                "id": "notification",
                "proceeding_id": "merits",
                "kind": "notification",
                "exhibit_ids": ["notice"],
            },
        ],
        "links": [
            {"source_id": "urgent", "target_id": "merits", "kind": "suspends"},
        ],
        **fields,
    }


class DossierTest(unittest.IsolatedAsyncioTestCase):
    def test_filing_render_uses_only_the_current_dossier_and_cited_exhibits(
        self,
    ) -> None:
        dossier = Dossier.model_validate(_dossier())
        petition = render_filing(dossier, "petition")
        self.assertIn("Décision contestée", petition)
        self.assertIn("Administration publique", petition)
        self.assertIn(r"\DeclarerPiece{1}{Notification reçue}", petition)
        self.assertNotIn("PRIVATE", petition)
        self.assertNotIn("UNCITED", petition)

        brief = render_filing(dossier, "brief")
        self.assertIn("Mémoire de réponse.", brief)
        self.assertNotIn(r"\DeclarerPiece", brief)
        with self.assertRaisesRegex(ValueError, "Unknown litigation filing"):
            render_filing(dossier, "filing-in-another-dossier")

    def test_party_kind_controls_the_public_address(self) -> None:
        for kind, prefix in (
            ("natural_person", "demeurant"),
            ("legal_person", "dont le siège est situé"),
        ):
            dossier = Dossier.model_validate(
                _dossier(
                    parties=[
                        {
                            "id": "administration",
                            "name": "Exemple",
                            "party_kind": kind,
                            "public_postal_address": "1 rue du Test",
                        },
                        {"id": "claimant", "name": "PRIVATE_CLAIMANT"},
                    ]
                )
            )
            self.assertIn(
                f"{prefix} 1 rue du Test", render_filing(dossier, "petition")
            )
            self.assertEqual(Dossier.model_validate(dossier.wire()), dossier)

    def test_rep_and_duplique_select_the_correct_procedure_and_signature(
        self,
    ) -> None:
        dossier = Dossier.model_validate(
            _dossier(
                proceedings=[
                    _proceeding("merits", "exces_pouvoir"),
                    _proceeding("urgent", "refere_suspension"),
                ],
                briefs=[
                    {
                        "id": "brief",
                        "proceeding_id": "merits",
                        "kind": "duplique",
                        "body": "Réponse.",
                    }
                ],
            )
        )
        petition = render_filing(dossier, "petition")
        brief = render_filing(dossier, "brief")
        self.assertIn(r"\DeclarerDossier{redaction}{}{rep}", petition)
        self.assertIn(r"\TypeMemoire{duplique}", brief)
        self.assertIn(r"\SignatureActe", brief)
        self.assertNotIn("PRIVATE", petition + brief)

    def test_dossier_rejects_duplicate_ids_and_invalid_party_roles(
        self,
    ) -> None:
        cases: tuple[tuple[str, list[JsonValue]], ...] = (
            (
                "Duplicate dossier identifier",
                [_proceeding("merits", "fond"), _proceeding("merits", "fond")],
            ),
            (
                "Invalid party in proceeding",
                [
                    _proceeding(
                        "merits", "fond", claimant_ids=["administration"]
                    )
                ],
            ),
            (
                "Invalid party in proceeding",
                [_proceeding("merits", "fond", defendant_ids=["unknown"])],
            ),
        )
        for message, proceedings in cases:
            with (
                self.subTest(proceedings=proceedings),
                self.assertRaisesRegex(ValidationError, message),
            ):
                Dossier.model_validate(_dossier(proceedings=proceedings))

    def test_filings_resolve_unique_exhibits_and_earlier_responses(
        self,
    ) -> None:
        cases: tuple[tuple[str, dict[str, JsonValue]], ...] = (
            (
                "Unknown proceeding or exhibit in filing",
                {"proceeding_id": "outside"},
            ),
            (
                "Unknown proceeding or exhibit in filing",
                {"exhibit_ids": ["outside"]},
            ),
            (
                "Unknown proceeding or exhibit in filing",
                {"exhibit_ids": ["notice", "notice"]},
            ),
            (
                "Response must cite an earlier filing",
                {"proceeding_id": "urgent", "responds_to": "petition"},
            ),
            (
                "Response must cite an earlier filing",
                {"responds_to": "later"},
            ),
        )
        for message, fields in cases:
            brief: dict[str, JsonValue] = {
                "id": "brief",
                "proceeding_id": "merits",
                "kind": "replique",
                "body": "Réponse.",
                **fields,
            }
            later: dict[str, JsonValue] = {
                "id": "later",
                "proceeding_id": "merits",
                "kind": "observations",
                "body": "Observations.",
            }
            with (
                self.subTest(fields=fields),
                self.assertRaisesRegex(ValidationError, message),
            ):
                Dossier.model_validate(_dossier(briefs=[brief, later]))

    def test_events_require_local_proceedings_and_unique_local_exhibits(
        self,
    ) -> None:
        cases: tuple[tuple[str, list[JsonValue], str], ...] = (
            ("outside", ["notice"], "Unknown proceeding or exhibit"),
            ("merits", ["outside"], "Unknown proceeding or exhibit"),
            ("merits", ["notice", "notice"], "Duplicate exhibit"),
        )
        for proceeding_id, exhibit_ids, message in cases:
            with (
                self.subTest(
                    proceeding_id=proceeding_id, exhibit_ids=exhibit_ids
                ),
                self.assertRaisesRegex(ValidationError, message),
            ):
                Dossier.model_validate(
                    _dossier(
                        events=[
                            {
                                "id": "notification",
                                "proceeding_id": proceeding_id,
                                "kind": "notification",
                                "exhibit_ids": exhibit_ids,
                            }
                        ]
                    )
                )

    def test_link_relationships_enforce_endpoints_regimes_and_direction(
        self,
    ) -> None:
        cases = (
            ("Invalid proceeding relationship", "merits", "merits", "related"),
            ("Invalid proceeding relationship", "merits", "outside", "appeals"),
            ("Suspension requires", "merits", "urgent", "suspends"),
            ("Suspension requires", "urgent", "interim", "suspends"),
        )
        for message, source, target, kind in cases:
            with (
                self.subTest(source=source, target=target, kind=kind),
                self.assertRaisesRegex(ValidationError, message),
            ):
                Dossier.model_validate(
                    _dossier(
                        proceedings=[
                            _proceeding("merits", "fond"),
                            _proceeding("urgent", "refere_suspension"),
                            _proceeding("interim", "refere_liberte"),
                        ],
                        links=[
                            {
                                "source_id": source,
                                "target_id": target,
                                "kind": kind,
                            }
                        ],
                    )
                )
        for kind in ("joined", "related", "appeals"):
            links: list[JsonValue] = [
                {"source_id": "merits", "target_id": "urgent", "kind": kind},
                {"source_id": "urgent", "target_id": "merits", "kind": kind},
            ]
            if kind == "appeals":
                dossier = Dossier.model_validate(_dossier(links=links))
                self.assertEqual(len(dossier.links), 2)
            else:
                with self.assertRaisesRegex(
                    ValidationError, "Duplicate proceeding"
                ):
                    Dossier.model_validate(_dossier(links=links))

    async def test_published_handler_pins_command_and_normalizes_the_dossier(
        self,
    ) -> None:
        manifest = PluginManifest.model_validate_json(
            files("galadril_plugins.recours_contentieux_administratif")
            .joinpath("plugin.json")
            .read_bytes()
        )
        step = PipelineStep.model_validate(
            {
                "step": "validate",
                "type": "algorithm",
                "capability_id": "recours_contentieux_administratif.algorithm.dossier",
            }
        )
        foundation = PluginManifest.model_validate_json(
            files("galadril_plugins.law").joinpath("plugin.json").read_bytes()
        )
        registry = PluginRegistry((foundation, manifest))
        handler = registry.handler(
            PluginScope("tenant-a", "pipeline", "revision", "execution-a"), step
        )
        command = PipelineCommand.model_validate(
            {
                "correlation_id": uuid4(),
                "tenant_id": "tenant-a",
                "pipeline": "execution-a",
                "step": "validate",
                "step_type": "algorithm",
                "resource_class": "cpu",
                "payload": {"law_dossier": _dossier(), "keep": True},
            }
        )
        invalid = command.model_copy(
            update={"payload": {"law_dossier": _dossier(id="PRIVATE_DOSSIER!")}}
        )
        with self.assertRaisesRegex(
            PluginExecutionError, "^Plugin step execution failed$"
        ):
            await handler.execute(invalid, step)
        with self.assertRaisesRegex(ValueError, "tenant does not match"):
            await handler.execute(
                invalid.model_copy(update={"tenant_id": "tenant-b"}), step
            )
        with self.assertRaisesRegex(ValueError, "published binding"):
            await handler.execute(
                command.model_copy(update={"pipeline": "execution-b"}), step
            )
        with self.assertRaisesRegex(ValueError, "published binding"):
            await handler.execute(
                command.model_copy(update={"step": "other"}), step
            )

        proposal = registry.proposal_contract(
            "recours_contentieux_administratif.algorithm.normalize_dossier",
            "0.4.0",
        )
        self.assertEqual(
            proposal.path,
            "galadril_plugins.recours_contentieux_administratif.litigation.dossier.propose_dossier",
        )
        from galadril_plugins.recours_contentieux_administratif.litigation.dossier import (
            propose_dossier,
        )

        output = await handler.execute(command, step)
        self.assertEqual(output["keep"], True)
        wire = Dossier.model_validate(output["law_dossier"])
        self.assertEqual(wire.id, "dossier")
        self.assertEqual(wire.petition.filed_on, date(2026, 1, 3))
        self.assertEqual(wire.petition.subject, "Décision contestée")
        self.assertNotEqual(
            output["law_dossier"], command.payload["law_dossier"]
        )
        self.assertEqual(output["law_dossier"], wire.wire())
        self.assertEqual(
            proposal.validate_output(
                await propose_dossier(command.payload["law_dossier"], {})
            ),
            {"law_dossier": output["law_dossier"]},
        )
        wrong_filing = _dossier()
        petition = wrong_filing["petition"]
        assert isinstance(petition, dict)
        petition["proceeding_id"] = "foreign"
        with self.assertRaises(ValidationError):
            await propose_dossier(wrong_filing, {})


if __name__ == "__main__":
    unittest.main()
