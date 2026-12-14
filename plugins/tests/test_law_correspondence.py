"""Generate owner-reviewed letter variables from one authorized proceeding."""

import unittest
from datetime import date
from itertools import permutations
from uuid import UUID

from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceContext,
    InstanceSearch,
    VaultReference,
)
from galadril_plugins.recours_contentieux_administratif.litigation.correspondence import (
    prepare_letter,
)
from galadril_plugins.recours_contentieux_administratif.litigation.letter_request import (
    LetterBindings,
    reviewed_request,
)
from pydantic import JsonValue


def _id(number: int) -> str:
    return str(UUID(int=number))


def _row(
    number: int,
    symbol: str,
    *,
    fields: dict[str, JsonValue] | None = None,
    roles: dict[str, tuple[str, ...]] | None = None,
) -> Instance:
    return Instance(
        tenant_id="test",
        actor_id="owner",
        workspace_id=_id(100),
        installation_id=_id(101),
        instance_id=_id(number),
        revision=2,
        definition=DefinitionPin(
            ontology_id="law.socle",
            module_version="1",
            source_revision="commit",
            generation="a" * 32,
            sha256="b" * 64,
            symbol=symbol,
            kind="relation" if roles else "entity",
        ),
        state="active",
        body=InstanceBody(fields=fields or {}, roles=roles or {}),
    )


def _bindings() -> LetterBindings:
    return LetterBindings(
        activation_revision=_id(12),
        template_id="a" * 32,
        template_version="b" * 64,
        party_name=VaultReference(
            reference="00000000-0000-4000-8000-000000000001", revision=1
        ),
        party_address=VaultReference(
            reference="00000000-0000-4000-8000-000000000002", revision=2
        ),
    )


class Records:
    def __init__(self) -> None:
        self.case = _row(1, "Case", fields={"title": "Not for disclosure"})
        self.proceeding = _row(2, "Proceeding", fields={"number": "P2"})
        self.filing = _row(
            3,
            "Filing",
            fields={
                "title": "Confirmation",
                "kind": "courrier",
                "body": "Texte & objet",
                "revision_number": "1",
            },
        )
        self.court = _row(
            4, "Court", fields={"name": "Tribunal", "postal_address": "Greffe"}
        )
        self.link = _row(
            5,
            "CaseFilings",
            roles={
                "source": (_id(1),),
                "proceeding": (_id(2),),
                "target": (_id(3),),
            },
        )
        self.venue = _row(
            6,
            "ProceedingCourt",
            roles={"source": (_id(2),), "target": (_id(4),)},
        )
        self.proceedings = _row(
            7,
            "CaseProceedings",
            roles={"source": (_id(1),), "target": (_id(2),)},
        )
        self.roots: tuple[Instance, ...] = (
            self.case,
            self.proceeding,
            self.filing,
        )
        self.calls: list[str] = []

    async def search(self, query: InstanceSearch) -> tuple[Instance, ...]:
        if query != InstanceSearch(
            symbol="ProceedingCourt", related_to=_id(2), limit=2
        ):
            raise AssertionError("Unexpected venue query")
        return (self.venue, *self.extra_venues)

    extra_venues: tuple[Instance, ...] = ()

    async def context(self, instance_id: str) -> InstanceContext:
        self.calls.append(instance_id)
        if instance_id == _id(1):
            return InstanceContext(
                version=1, instances=(*self.roots, self.link, self.proceedings)
            )
        if instance_id == _id(2):
            return InstanceContext(
                version=1, instances=(self.proceeding, self.venue, self.court)
            )
        raise AssertionError("Overbroad traversal")


class LetterTest(unittest.IsolatedAsyncioTestCase):
    async def test_order_does_not_change_correspondence_or_release_private_details(
        self,
    ) -> None:
        records = Records()
        for roots in permutations(records.roots):
            records.roots = roots
            result = await prepare_letter(
                records,
                case_id=_id(1),
                proceeding_id=_id(2),
                filing_id=_id(3),
                signed_on=date(2026, 1, 2),
            )
            self.assertEqual(
                result.variables,
                {
                    "court": "Tribunal",
                    "registry_address": "Greffe",
                    "number": "P2",
                    "subject": "Confirmation",
                    "body": "Texte & objet",
                    "document_date": "02/01/2026",
                },
            )
            self.assertEqual(
                {source.instance_id for source in result.sources},
                {_id(i) for i in range(1, 8)},
            )
            self.assertNotIn("Texte", repr(result))

    async def test_only_exact_reviewed_inputs_can_form_an_owner_request(
        self,
    ) -> None:
        records = Records()
        draft = await prepare_letter(
            records,
            case_id=_id(1),
            proceeding_id=_id(2),
            filing_id=_id(3),
            signed_on=date(2026, 1, 2),
        )
        bindings = _bindings()
        request = await reviewed_request(records, draft, bindings)
        document = request["document"]
        assert isinstance(document, dict)
        self.assertEqual(document["instance_id"], _id(1))
        self.assertEqual(document["instance_revision"], 2)
        self.assertEqual(
            document["sources"],
            [
                {"instance_id": _id(i), "instance_revision": 2}
                for i in range(1, 8)
            ],
        )
        self.assertEqual(document["variables"], draft.variables)
        self.assertEqual(
            document["bindings"],
            [
                {
                    "slot": "party_name",
                    "revision": 1,
                    "reference": bindings.party_name.reference,
                },
                {
                    "slot": "party_address",
                    "revision": 2,
                    "reference": bindings.party_address.reference,
                },
            ],
        )
        self.assertNotIn("Not for disclosure", str(document))
        records.court = _row(
            4, "Court", fields={"name": "Changed", "postal_address": "Greffe"}
        )
        with self.assertRaises(ValueError):
            await reviewed_request(records, draft, bindings)

    async def test_same_text_with_changed_relation_revision_requires_review(
        self,
    ) -> None:
        records = Records()
        draft = await prepare_letter(
            records,
            case_id=_id(1),
            proceeding_id=_id(2),
            filing_id=_id(3),
            signed_on=date(2026, 1, 2),
        )
        records.link = records.link.model_copy(update={"revision": 3})
        with self.assertRaisesRegex(ValueError, "updated letter sources"):
            await reviewed_request(records, draft, _bindings())

    async def test_oversized_envelope_is_refused_before_handoff(self) -> None:
        records = Records()
        records.filing = _row(
            3,
            "Filing",
            fields={**records.filing.body.fields, "body": "é" * 16384},
        )
        records.roots = (records.case, records.proceeding, records.filing)
        draft = await prepare_letter(
            records,
            case_id=_id(1),
            proceeding_id=_id(2),
            filing_id=_id(3),
            signed_on=date(2026, 1, 2),
        )
        with self.assertRaisesRegex(ValueError, "request limit"):
            await reviewed_request(records, draft, _bindings())

    async def test_second_court_outside_the_projection_blocks_handoff(
        self,
    ) -> None:
        records = Records()
        draft = await prepare_letter(
            records,
            case_id=_id(1),
            proceeding_id=_id(2),
            filing_id=_id(3),
            signed_on=date.today(),
        )
        records.extra_venues = (
            _row(
                80,
                "ProceedingCourt",
                roles={"source": (_id(2),), "target": (_id(90),)},
            ),
        )
        with self.assertRaisesRegex(ValueError, "ambiguous letter source"):
            await reviewed_request(records, draft, _bindings())

    async def test_missing_or_foreign_link_denied_before_venue_read(
        self,
    ) -> None:
        for role in ("source", "target", "proceeding"):
            records = Records()
            records.link = _row(
                5,
                "CaseFilings",
                roles={**records.link.body.roles, role: (_id(90),)},
            )
            with self.assertRaises(ValueError):
                await prepare_letter(
                    records,
                    case_id=_id(1),
                    proceeding_id=_id(2),
                    filing_id=_id(3),
                    signed_on=date.today(),
                )
            self.assertEqual(records.calls, [_id(1)])


if __name__ == "__main__":
    unittest.main()
