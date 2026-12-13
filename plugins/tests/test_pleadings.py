"""Authorized, deterministic generation from one filing and its supporting records."""

import json
import unittest
from dataclasses import replace
from datetime import date
from importlib.resources import files
from itertools import permutations
from uuid import UUID

from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceSearch,
    VaultReference,
)
from galadril_plugins.recours_contentieux_administratif.litigation.letter_request import (
    LetterBindings,
)
from galadril_plugins.recours_contentieux_administratif.pleadings import (
    Selection,
    prepare_pleading,
    reviewed_pleading,
)
from pydantic import JsonValue, TypeAdapter


def uid(n: int) -> str:
    return str(UUID(int=n))


def record(
    n: int,
    symbol: str,
    roles: dict[str, tuple[str, ...]] | None = None,
    **fields: JsonValue,
) -> Instance:
    return Instance(
        tenant_id="test",
        actor_id="owner",
        workspace_id=uid(90),
        installation_id=uid(91),
        instance_id=uid(n),
        revision=1,
        state="active",
        definition=DefinitionPin(
            ontology_id="law.socle",
            module_version="0.7.0",
            source_revision="commit",
            generation="a" * 32,
            sha256="b" * 64,
            symbol=symbol,
            kind="relation" if roles else "entity",
        ),
        body=InstanceBody(
            fields=fields,
            roles=roles or {},
            documents=(f"{n:032x}",) if symbol == "Exhibit" else (),
        ),
    )


def edge(n: int, symbol: str, **roles: int | tuple[int, ...]) -> Instance:
    return record(
        n,
        symbol,
        {
            name: (uid(value),)
            if isinstance(value, int)
            else tuple(map(uid, value))
            for name, value in roles.items()
        },
    )


class Records:
    """Only exact entity lookups and bounded relation searches are available."""

    def __init__(self) -> None:
        self.revoked: set[str] = set()
        self.rows = {
            row.instance_id: row
            for row in (
                record(1, "Case", title="Secret title"),
                record(
                    2, "Proceeding", procedure="exces_pouvoir", number="2026-1"
                ),
                record(
                    3,
                    "Filing",
                    title="Annulation",
                    kind="requete",
                    revision_number="1",
                    body=r"Argument & \input{x}",
                ),
                record(
                    4, "Court", name="Tribunal fictif", postal_address="Greffe"
                ),
                record(5, "Party", name="Never disclose"),
                record(6, "Party", name="Commune fictive"),
                record(7, "Participation", quality="requérante"),
                record(8, "Participation", quality="défenderesse"),
                record(
                    9, "ContestedAct", title="Arrêté fictif", date="2026-01-03"
                ),
                record(
                    10,
                    "Exhibit",
                    number="1",
                    title="Arrêté",
                    passage="Not for export",
                ),
                record(11, "Exhibit", number="2", title="Reçu"),
                record(12, "Exhibit", number="3", title="Courrier"),
                record(
                    13,
                    "Position",
                    relief="Annuler l’arrêté.",
                    grounds="Incompétence",
                ),
                record(
                    14,
                    "ResearchNote",
                    question="Q",
                    analysis="Secret analysis",
                    source_kind="legislation",
                    source_id="Règle fictive",
                    source_version="A",
                    applicable_on="2026-01-03",
                    verified_on="2026-01-07",
                ),
                record(15, "Party", name="Association fictive"),
                record(16, "Participation", quality="corequérante"),
                edge(20, "CaseProceedings", source=1, target=2),
                edge(21, "CaseFilings", source=1, proceeding=2, target=3),
                edge(22, "ProceedingCourt", source=2, target=4),
                edge(23, "ProceedingClaimants", source=2, target=(5, 15)),
                edge(24, "ProceedingDefendants", source=2, target=6),
                edge(25, "Appearance", proceeding=2, participant=5, capacity=7),
                edge(26, "Appearance", proceeding=2, participant=6, capacity=8),
                edge(27, "ProceedingContestedActs", source=2, target=9),
                edge(
                    28,
                    "CaseExhibits",
                    source=1,
                    proceeding=2,
                    filing=3,
                    target=(10, 11, 12),
                ),
                edge(
                    29,
                    "CasePositions",
                    source=1,
                    proceeding=2,
                    filing=3,
                    party=5,
                    target=13,
                ),
                edge(
                    30,
                    "CaseResearch",
                    source=1,
                    proceeding=2,
                    position=13,
                    target=14,
                ),
                edge(
                    31, "Appearance", proceeding=2, participant=15, capacity=16
                ),
            )
        }

    async def get(self, instance_id: str) -> Instance:
        row = self.rows[instance_id]
        if self.revoked.intersection(row.body.documents):
            raise PermissionError("Attachment unavailable")
        return row

    async def search(self, query: InstanceSearch) -> tuple[Instance, ...]:
        return tuple(
            row
            for row in self.rows.values()
            if row.definition.symbol == query.symbol
            and any(query.related_to in ids for ids in row.body.roles.values())
        )[: query.limit]


class PleadingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.store = Records()
        self.selection = Selection(
            case_id=uid(1),
            proceeding_id=uid(2),
            filing_id=uid(3),
            author_id=uid(5),
            signed_on=date(2026, 1, 10),
        )
        self.bindings = LetterBindings(
            activation_revision=uid(90),
            template_id="a" * 32,
            template_version="b" * 64,
            party_name=VaultReference(
                reference="00000000-0000-4000-8000-000000000001", revision=1
            ),
            party_address=VaultReference(
                reference="00000000-0000-4000-8000-000000000002", revision=1
            ),
        )

    async def test_preparatory_findings_expire_with_their_case(self) -> None:
        from galadril_plugins.recours_contentieux_administratif.litigation.inquiry import (
            Inquiry,
        )
        from galadril_plugins.recours_contentieux_administratif.litigation.research_graph import (
            record_inquiry,
        )

        class Writer:
            def __init__(self) -> None:
                self.saved: list[Instance] = []

            async def entity(
                self,
                symbol: str,
                *,
                documents: tuple[str, ...] = (),
                **fields: JsonValue,
            ) -> Instance:
                row = record(100 + len(self.saved), symbol)
                row = row.model_copy(
                    update={
                        "body": InstanceBody(fields=fields, documents=documents)
                    }
                )
                self.saved.append(row)
                return row

            async def link(
                self, symbol: str, **roles: Instance | tuple[Instance, ...]
            ) -> None:
                self.saved.append(
                    record(
                        100 + len(self.saved),
                        symbol,
                        {
                            key: tuple(
                                item.instance_id
                                for item in (
                                    value
                                    if isinstance(value, tuple)
                                    else (value,)
                                )
                            )
                            for key, value in roles.items()
                        },
                    )
                )

        inquiry = Inquiry.model_validate(
            {
                "issues": [
                    dict(
                        topic=topic,
                        rule="Condition de renouvellement",
                        conditions="Durée du stage",
                        on=date(2025, 1, 1),
                        support=["D01"],
                        against=["D02"],
                        objection="Interruption",
                        gap="Une attestation manque",
                        authorities=[],
                    )
                    for topic in ("venue", "admissibility", "power", "merits")
                ],
                "versions": [],
            }
        )
        case = await self.store.get(uid(1))
        graph = await record_inquiry(
            Writer(),
            case=case,
            proceeding=await self.store.get(uid(2)),
            claimant=await self.store.get(uid(5)),
            aliases={"D01": "a" * 32, "D02": "b" * 32},
            inquiry=inquiry,
            observed=inquiry.evidence(),
            consulted={},
            day=date(2025, 1, 2),
        )
        self.store.rows.update({row.instance_id: row for row in graph.records})
        self.assertFalse(graph.labels)
        assessments = [
            row
            for row in graph.records
            if row.definition.symbol == "FactAssessment"
        ]
        self.assertEqual(len(assessments), 12)
        self.assertEqual(assessments[1].body.documents, ("b" * 32,))
        await graph.recheck(self.store)
        self.assertEqual(len(graph.questions), 4)
        self.assertNotIn("Une attestation manque", repr(graph.questions))
        note = await graph.recall(self.store, "q1")
        self.assertEqual(note["support"], ["D01"])
        self.assertEqual(note["against"], ["D02"])
        self.assertEqual(note["gap"], "Une attestation manque")
        self.assertNotIn("a" * 32, json.dumps(note))
        self.assertNotIn("Secret title", json.dumps(note))
        self.assertNotIn("merits", json.dumps(note))
        with self.assertRaises(ValueError):
            await graph.recall(self.store, "absent")
        self.store.revoked.add("b" * 32)
        with self.assertRaises(PermissionError):
            await graph.recall(self.store, "q1")
        self.store.revoked.clear()
        self.store.rows[uid(1)] = case.model_copy(update={"revision": 2})
        with self.assertRaises(ValueError):
            await graph.recheck(self.store)

    async def test_knowledge_graph_rechecks_every_evidence_endpoint(
        self,
    ) -> None:
        from galadril_plugins.recours_contentieux_administratif.litigation.research_graph import (
            WorkingRecord,
        )

        exhibit = await self.store.get(uid(11))
        authority = await self.store.get(uid(14))
        graph = WorkingRecord(
            (authority, exhibit),
            {},
            {},
            {},
            (
                await self.store.get(uid(1)),
                await self.store.get(uid(2)),
                await self.store.get(uid(5)),
            ),
        )
        await graph.recheck(self.store)
        self.store.revoked.update(exhibit.body.documents)
        with self.assertRaises(PermissionError):
            await graph.recheck(self.store)
        self.store.revoked.clear()
        self.store.rows[uid(14)] = authority.model_copy(update={"revision": 2})
        with self.assertRaises(ValueError):
            await graph.recheck(self.store)

    async def test_signing_city_is_explicit_and_optional(self) -> None:
        draft = await prepare_pleading(self.store, self.selection)
        self.assertEqual(draft.variables["signature_city"], "")
        fields = self.selection.model_dump()
        fields["signature_city"] = "La Roche-sur-Yon"
        selected = Selection.model_validate(fields)
        located = await prepare_pleading(self.store, selected)
        self.assertEqual(
            located.variables["signature_city"], "La Roche-sur-Yon"
        )
        self.assertEqual(located.sources, draft.sources)
        for invalid in ("  ", "Nantes\nBrest", "x" * 129, r"\input{file}"):
            with self.assertRaises(ValueError):
                Selection.model_validate({**fields, "signature_city": invalid})

    async def test_chronology_is_scoped_to_the_selected_filing(self) -> None:
        entry = record(
            40,
            "TimelineEntry",
            occurred_on="2026-01-03",
            description="L’administration notifie l’acte.",
        )
        self.store.rows[uid(40)] = entry.model_copy(
            update={
                "body": InstanceBody(
                    fields=entry.body.fields, documents=(f"{11:032x}",)
                )
            }
        )
        self.store.rows[uid(41)] = edge(
            41, "CaseTimeline", source=1, proceeding=2, filing=3, target=40
        )
        draft = await prepare_pleading(self.store, self.selection)
        self.assertEqual(
            draft.variables["facts"],
            "2|Le 3 janvier 2026, l’administration notifie l’acte.",
        )
        self.store.rows[uid(41)] = edge(
            41, "CaseTimeline", source=1, proceeding=2, filing=39, target=40
        )
        fresh = await prepare_pleading(self.store, self.selection)
        self.assertEqual(fresh.variables["facts"], "")

    async def test_filing_rejects_working_aliases_before_compilation(
        self,
    ) -> None:
        for index, field, value in (
            (3, "body", "Les courriels M01, M02, M03 montrent une difficulté."),
            (3, "body", "Voir [d04]."),
            (3, "body", "Pièces à vérifier : D02."),
            (3, "title", "Annulation du refus M12"),
            (
                13,
                "relief",
                "de mettre à sa charge une somme au titre des frais",
            ),
            (11, "title", "scan_2024_10_17.pdf"),
        ):
            with self.subTest(field=field, value=value):
                store = Records()
                source = store.rows[uid(index)]
                body = source.body.model_copy(
                    update={"fields": {**source.body.fields, field: value}}
                )
                store.rows[uid(index)] = source.model_copy(
                    update={"body": body}
                )
                with self.assertRaises(ValueError):
                    await prepare_pleading(store, self.selection)

    async def test_party_kind_and_appearance_are_independent(self) -> None:
        for kind, prefix in (
            ("natural_person", "demeurant"),
            ("legal_person", "dont le siège est situé"),
            ("other", ""),
        ):
            self.store.rows[uid(5)] = record(
                5,
                "Party",
                name="Private",
                party_kind=kind,
                public_postal_address="Not the vault",
            )
            draft = await prepare_pleading(self.store, self.selection)
            self.assertEqual(draft.variables["address_intro"], prefix)
            self.assertNotIn("Not the vault", str(draft.variables))
            self.assertNotIn("sans avocat", draft.variables["quality"])
        self.store.rows[uid(5)] = record(
            5, "Party", name="Private", party_kind="natural_person"
        )
        self.store.rows[uid(7)] = record(
            7,
            "Participation",
            quality="requérant",
            representation="self_represented",
        )
        draft = await prepare_pleading(self.store, self.selection)
        self.assertEqual(
            draft.variables["quality"],
            "requérant, agissant en son nom propre, sans avocat",
        )
        self.store.rows[uid(40)] = record(40, "Party", name="Me Exemple")
        self.store.rows[uid(25)] = edge(
            25,
            "Appearance",
            proceeding=2,
            participant=5,
            capacity=7,
            representative=40,
        )
        with self.assertRaises(ValueError):
            await prepare_pleading(self.store, self.selection)
        for mode, word in (
            ("counsel", "avocat"),
            ("agent", "mandataire"),
            ("statutory_representative", "représentant légal"),
        ):
            self.store.rows[uid(7)] = record(
                7, "Participation", quality="requérant", representation=mode
            )
            draft = await prepare_pleading(self.store, self.selection)
            self.assertEqual(
                draft.variables["quality"],
                f"requérant, ayant pour {word} Me Exemple",
            )
            self.assertNotIn("siège", draft.variables["address_intro"])
        self.store.rows[uid(25)] = edge(
            25, "Appearance", proceeding=2, participant=5, capacity=7
        )
        with self.assertRaises(ValueError):
            await prepare_pleading(self.store, self.selection)

    async def test_party_addresses_do_not_depend_on_counsel(self) -> None:
        self.store.rows[uid(6)] = record(
            6,
            "Party",
            name="Commune",
            party_kind="legal_person",
            public_postal_address="1 rue du Test",
        )
        self.store.rows[uid(15)] = record(
            15,
            "Party",
            name="Coauteur",
            party_kind="natural_person",
            public_postal_address="2 rue du Test",
        )
        draft = await prepare_pleading(self.store, self.selection)
        self.assertEqual(
            draft.variables["opponents"],
            "Commune, dont le siège est situé 1 rue du Test",
        )
        self.assertIn("demeurant 2 rue du Test", draft.variables["coparties"])
        self.assertEqual(draft.variables["address_intro"], "")

    async def test_statutory_representation_and_dated_subject(self) -> None:
        self.store.rows[uid(6)] = record(
            6,
            "Party",
            name="Commune fictive",
            party_kind="legal_person",
            public_postal_address="1 rue du Test",
        )
        self.store.rows[uid(8)] = record(
            8,
            "Participation",
            quality="défenderesse",
            representation="statutory_representative",
        )
        self.store.rows[uid(40)] = record(
            40, "Party", name="son maire en exercice"
        )
        self.store.rows[uid(26)] = edge(
            26,
            "Appearance",
            proceeding=2,
            participant=6,
            capacity=8,
            representative=40,
        )
        self.store.rows[uid(9)] = record(
            9,
            "ContestedAct",
            title="Refus du 3 janvier 2026 de délivrer le titre",
            date="2026-01-03",
        )
        self.store.rows[uid(3)] = record(
            3,
            "Filing",
            title="Annulation du refus du 3 janvier 2026 de délivrer le titre",
            kind="requete",
            revision_number="1",
            body="Argument",
        )
        draft = await prepare_pleading(self.store, self.selection)
        self.assertEqual(
            draft.variables["subject"],
            "Annulation du refus du 3 janvier 2026 de délivrer le titre",
        )
        self.assertEqual(
            draft.variables["opponents"],
            "Commune fictive, dont le siège est situé 1 rue du Test, représentée par son maire en exercice",
        )

    async def test_subject_never_repeats_a_linked_act_to_add_its_date(
        self,
    ) -> None:
        self.store.rows[uid(9)] = record(
            9,
            "ContestedAct",
            title="du refus d’autorisation notifié le 5 janvier 2026",
            date="2026-01-03",
        )
        self.store.rows[uid(3)] = record(
            3,
            "Filing",
            title="Annulation du refus d’autorisation notifié le 5 janvier 2026",
            kind="requete",
            revision_number="1",
            body="Argument",
        )
        draft = await prepare_pleading(self.store, self.selection)
        self.assertEqual(draft.variables["subject"].count("refus"), 1)
        self.assertIn("3 janvier 2026", draft.variables["subject"])
        self.assertIn("5 janvier 2026", draft.variables["subject"])

    async def test_numbered_inventory_is_order_independent(self) -> None:
        for order in permutations((10, 11, 12)):
            self.store.rows[uid(28)] = edge(
                28,
                "CaseExhibits",
                source=1,
                proceeding=2,
                filing=3,
                target=order,
            )
            self.store.rows = dict(reversed(self.store.rows.items()))
            draft = await prepare_pleading(self.store, self.selection)
            self.assertEqual(
                draft.variables["exhibits"],
                "1. Arrêté\n\n2. Reçu\n\n3. Courrier",
            )
            self.assertEqual(draft.variables["procedure"], "rep")
            self.assertEqual(draft.variables["quality"], "requérante")
            self.assertIn("Association fictive", draft.variables["coparties"])
            self.assertIn("Commune fictive", draft.variables["opponents"])
            self.assertIn("Arrêté fictif", draft.variables["contested"])
            self.assertNotIn("défenderesse", draft.variables["opponents"])
            self.assertEqual(
                draft.variables["subject"],
                "Annulation — Arrêté fictif du 03/01/2026",
            )
            self.assertIn("Règle fictive", draft.variables["references"])
            self.assertEqual(draft.variables["relief"], "Annuler l’arrêté.")
            self.assertNotIn("Tribunal", repr(draft))

    async def test_compiler_accepts_only_text_and_vault_references(
        self,
    ) -> None:
        draft = await prepare_pleading(self.store, self.selection)
        request = await reviewed_pleading(self.store, draft, self.bindings)
        doc = request["document"]
        assert isinstance(doc, dict)
        self.assertEqual(doc["variables"], draft.variables)
        self.assertEqual(
            doc["sources"],
            [
                {"instance_id": key, "instance_revision": row.revision}
                for key, row in sorted(self.store.rows.items())
            ],
        )
        self.assertNotIn(f"{10:032x}", json.dumps(request))
        self.assertNotIn("source", doc)
        self.assertNotIn("Never disclose", json.dumps(request))
        self.assertNotIn("Secret", json.dumps(request))
        self.assertNotIn("Not for export", json.dumps(request))
        self.assertIn(self.bindings.party_name.reference, str(doc["bindings"]))
        template = files(
            "galadril_plugins.recours_contentieux_administratif"
        ).joinpath("pleadings.json")
        packaged = TypeAdapter(dict[str, JsonValue]).validate_json(
            template.read_bytes()
        )
        variables = packaged["variables"]
        assert isinstance(variables, dict)
        self.assertEqual(
            set(variables),
            set(draft.variables) | {"vault_party_name", "vault_party_address"},
        )

    async def test_unlinked_exhibit_cannot_enter_the_inventory(self) -> None:
        item = self.store.rows[uid(10)]
        self.store.rows[uid(10)] = item.model_copy(
            update={"body": InstanceBody(fields=item.body.fields)}
        )
        with self.assertRaisesRegex(ValueError, "Library"):
            await prepare_pleading(self.store, self.selection)

    async def test_revoked_file_blocks_reviewed_inventory(self) -> None:
        draft = await prepare_pleading(self.store, self.selection)
        self.store.revoked.add(f"{10:032x}")
        with self.assertRaises(PermissionError):
            await reviewed_pleading(self.store, draft, self.bindings)

    async def test_relinked_document_or_stale_scope_requires_review(
        self,
    ) -> None:
        draft = await prepare_pleading(self.store, self.selection)
        for stale in (
            replace(draft, workspace_id=uid(88)),
            replace(draft, installation_id=uid(89)),
            replace(
                draft,
                selection=self.selection.model_copy(
                    update={"signed_on": date(2026, 1, 11)}
                ),
            ),
            replace(draft, sources=draft.sources[:-1]),
        ):
            with self.assertRaises(ValueError):
                await reviewed_pleading(self.store, stale, self.bindings)
        item = self.store.rows[uid(10)]
        body = InstanceBody(fields=item.body.fields, documents=("f" * 32,))
        self.store.rows[uid(10)] = item.model_copy(update={"body": body})
        with self.assertRaises(ValueError):
            await reviewed_pleading(self.store, draft, self.bindings)

    async def test_incomplete_or_inconsistent_graph_fails_closed(self) -> None:
        for replacement in (
            edge(21, "CaseFilings", source=1, proceeding=91, target=3),
            edge(25, "Appearance", proceeding=2, participant=6, capacity=7),
            edge(27, "ProceedingContestedActs", source=90, target=9),
            edge(
                28, "CaseExhibits", source=90, proceeding=2, filing=3, target=10
            ),
            edge(
                30,
                "CaseResearch",
                source=90,
                proceeding=2,
                position=13,
                target=14,
            ),
            record(
                3, "Filing", title="Annulation", kind="defense", body="Argument"
            ),
            record(2, "Proceeding", procedure="unknown"),
            edge(
                29,
                "CasePositions",
                source=90,
                proceeding=2,
                filing=3,
                party=5,
                target=13,
            ),
            edge(32, "ProceedingCourt", source=2, target=4),
            record(11, "Exhibit", number="1", title="Duplicate"),
            record(11, "Exhibit", number="4", title="Gap"),
            record(11, "Exhibit", number="02", title="Noncanonical"),
            record(
                14,
                "ResearchNote",
                source_id="Rule",
                source_version="A",
                applicable_on="2026-01-01",
                verified_on="2026-01-11",
            ),
            self.store.rows[uid(11)].model_copy(
                update={"tenant_id": "foreign"}
            ),
            self.store.rows[uid(11)].model_copy(update={"state": "retired"}),
        ):
            with self.subTest(row=replacement.instance_id):
                store = Records()
                store.rows[replacement.instance_id] = replacement
                with self.assertRaises(ValueError):
                    await prepare_pleading(store, self.selection)

    async def test_defence_and_reply_keep_continuous_existing_numbers(
        self,
    ) -> None:
        for kind, author, position in (
            ("defense", 6, "defendeur"),
            ("replique", 5, "requerant"),
        ):
            store = Records()
            store.rows[uid(3)] = record(
                3,
                "Filing",
                title="Réponse",
                kind=kind,
                body="Observations",
                revision_number="2",
            )
            store.rows[uid(28)] = edge(
                28,
                "CaseExhibits",
                source=1,
                proceeding=2,
                filing=3,
                target=(11, 12),
            )
            store.rows[uid(29)] = edge(
                29,
                "CasePositions",
                source=1,
                proceeding=2,
                filing=3,
                party=author,
                target=13,
            )
            choice = self.selection.model_copy(
                update={"author_id": uid(author)}
            )
            draft = await prepare_pleading(store, choice)
            self.assertEqual(draft.variables["brief"], kind)
            self.assertEqual(draft.variables["position"], position)
            self.assertEqual(
                draft.variables["exhibits"], "2. Reçu\n\n3. Courrier"
            )

    async def test_citations_and_locators_are_derived_from_reviewed_sources(
        self,
    ) -> None:
        self.store.rows[uid(32)] = edge(
            32, "AuthorityTreatment", research=14, jurisdiction=33, citation=34
        )
        self.store.rows[uid(33)] = record(
            33, "LegalOrder", identifier="TEST", name="Fictif", traditions=[]
        )
        self.store.rows[uid(34)] = record(
            34,
            "AuthorityCitation",
            citation="Autorité fictive",
            locator="§ 8",
            assessed_on="2026-01-08",
            treatment="applied",
            weight="persuasive",
            proposition="Q",
            rationale="Hidden",
        )
        draft = await prepare_pleading(self.store, self.selection)
        self.assertIn("Autorité fictive, § 8", draft.variables["references"])
        self.assertNotIn("Hidden", draft.variables["references"])
        del self.store.rows[uid(32)]
        with self.assertRaises(ValueError):
            await reviewed_pleading(self.store, draft, self.bindings)

    async def test_invalid_date_is_redacted(self) -> None:
        self.store.rows[uid(9)] = record(
            9, "ContestedAct", title="Arrêté", date="Confidential"
        )
        with self.assertRaises(ValueError) as raised:
            await prepare_pleading(self.store, self.selection)
        self.assertNotIn("Confidential", str(raised.exception))

    async def test_reauthorize_every_relation_and_entity_after_review(
        self,
    ) -> None:
        draft = await prepare_pleading(self.store, self.selection)
        for key, row in self.store.rows.items():
            with self.subTest(symbol=row.definition.symbol):
                store = Records()
                store.rows[key] = row.model_copy(update={"revision": 2})
                with self.assertRaises(ValueError):
                    await reviewed_pleading(store, draft, self.bindings)


if __name__ == "__main__":
    unittest.main()
