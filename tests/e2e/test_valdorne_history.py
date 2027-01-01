"""Court projection properties on synthetic, disjoint party histories."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest import IsolatedAsyncioTestCase, TestCase, main
from uuid import UUID

from business_persistence import OpenCase
from business_submission import Owner
from galadril_plugin_sdk.instances import DefinitionPin, Instance, InstanceBody
from pydantic import JsonValue
from valdorne_court import Act, Court, Event, Kind, Scenario, Side, View
from valdorne_history import History, Snapshot

_START = datetime(2030, 3, 5, 8, tzinfo=UTC)


class Visibility(TestCase):
    def test_idle_clock_never_commits_or_crosses_sides(self) -> None:
        for side in Side:
            history = History(side)
            for minutes in range(50):
                view = View(
                    side=side,
                    revision=0,
                    now=_START + timedelta(minutes=minutes),
                    acts=(),
                    documents={},
                    deadlines={},
                )
                self.assertEqual(history.advance(view).entries, ())
                self.assertEqual(len(history.snapshot().entries), 0)
                for other in Side:
                    if other != side:
                        with self.assertRaises(ValueError):
                            history.advance(
                                view.model_copy(update={"side": other})
                            )


class Progression(TestCase):
    def test_deadline_service_and_late_record(self) -> None:
        day = timedelta(days=1)
        events = (
            Event(
                kind=Kind.DEMAND,
                at=_START,
                name="brief",
                side=Side.CITY,
                due=_START + day,
                text="Mémoire",
            ),
            Event(
                kind=Kind.REMINDER,
                at=_START + 2 * day,
                name="brief",
                side=Side.CITY,
                due=_START + 4 * day,
                text="Rappel",
            ),
            Event(
                kind=Kind.FILE,
                at=_START + 3 * day,
                name="brief",
                side=Side.CITY,
            ),
            Event(
                kind=Kind.COMMUNICATE,
                at=_START + 4 * day,
                name="brief",
                text="Transmission",
            ),
            Event(
                kind=Kind.FORECAST,
                at=_START + 5 * day,
                hearing=_START + 14 * day,
                possible_at=_START + 6 * day,
                text="Prévision",
            ),
            Event(kind=Kind.ORDER, at=_START + 7 * day, text="Ordonnance"),
            Event(
                kind=Kind.FILE,
                at=_START + 8 * day,
                name="annex",
                side=Side.CITY,
            ),
            Event(kind=Kind.REOPEN, at=_START + 9 * day, text="Réouverture"),
            Event(
                kind=Kind.COMMUNICATE,
                at=_START + 10 * day,
                name="annex",
                text="Pièce",
            ),
        )
        court = Court(Scenario(events=events))
        histories = {side: History(side) for side in Side}
        for event in events:
            court.advance(event.at)
            if event.kind == Kind.FILE:
                court.submit(
                    Side.CITY,
                    event.name,
                    ("b" if event.name == "brief" else "c") * 64,
                )
            for side, history in histories.items():
                view = court.view(side)
                delta = history.advance(view)
                self.assertEqual(len(history.snapshot().entries), view.revision)
                self.assertEqual(history.advance(view).entries, ())
                self.assertEqual(
                    Snapshot.model_validate_json(
                        history.snapshot().model_dump_json()
                    ),
                    history.snapshot(),
                )
                if event.kind == Kind.ORDER:
                    self.assertEqual(
                        [x.act.kind for x in delta.entries],
                        [Kind.ORDER, Kind.CLOSE],
                    )
                    self.assertEqual(
                        [
                            change.key
                            for d in delta.entries
                            for change in d.changes
                        ],
                        ["close_at", "closed_at"],
                    )
                if side == Side.CLAIMANT and event.kind == Kind.FILE:
                    self.assertEqual(delta.entries, ())
                    self.assertNotIn(
                        event.name, history.snapshot().model_dump_json()
                    )
        entries = histories[Side.CITY].snapshot().entries
        self.assertEqual(
            [r.candidate_date for d in entries for r in d.deadlines],
            ["2030-03-06", "2030-03-09", None],
        )
        self.assertEqual(
            [d.timeline.kind for d in entries[:3]],
            ["notification", "notification", "filing"],
        )
        self.assertEqual(len(histories[Side.CLAIMANT].snapshot().entries), 6)

    def test_changed_notice_stale_clock_or_wrong_recipient_is_rejected(
        self,
    ) -> None:
        time = _START + timedelta(days=1)
        act = Act(
            kind=Kind.DEMAND,
            at=_START,
            side=Side.CITY,
            due=time,
            name="brief",
            text="Demande",
        )
        view = View(
            side=Side.CITY,
            now=_START,
            revision=1,
            acts=(act,),
            documents={},
            deadlines={"brief": time},
        )
        history = History(Side.CITY)
        with self.assertRaises(ValueError):
            History(Side.CLAIMANT).advance(
                view.model_copy(update={"side": Side.CLAIMANT})
            )
        with self.assertRaises(ValueError):
            History(Side.CITY).advance(
                view.model_copy(update={"now": _START - timedelta(days=1)})
            )
        history.advance(view)
        before = history.snapshot()
        for change in (
            {"now": _START - timedelta(seconds=1)},
            {"deadlines": dict[str, datetime]()},
            {"documents": {"x": "b" * 64}},
            {"acts": (act.model_copy(update={"text": "Autre"}),)},
            {"revision": 2},
        ):
            with self.assertRaises(ValueError):
                history.advance(view.model_copy(update=change))
            self.assertEqual(history.snapshot(), before)


class _Fixture:
    """Bounded test doubles using strict SDK values, without network privileges."""

    def __init__(self) -> None:
        self.rows: dict[str, Instance] = {}
        self.saved: list[Instance] = []
        self.revoked: set[str] = set()

    def row(self, symbol: str, body: InstanceBody) -> Instance:
        uid = str(UUID(int=len(self.rows) + 1))
        row = Instance(
            tenant_id="test",
            actor_id="owner",
            workspace_id=str(UUID(int=91)),
            installation_id=str(UUID(int=92)),
            instance_id=uid,
            revision=1,
            state="active",
            definition=DefinitionPin(
                ontology_id="law.core",
                module_version="0.8.0",
                source_revision="commit",
                generation="a" * 32,
                sha256="b" * 64,
                symbol=symbol,
                kind="relation" if body.roles else "entity",
            ),
            body=body,
        )
        self.rows[uid] = row
        self.saved.append(row)
        return row

    async def entity(
        self,
        symbol: str,
        *,
        documents: tuple[str, ...] = (),
        **fields: JsonValue,
    ) -> Instance:
        return self.row(
            symbol, InstanceBody(fields=fields, documents=documents)
        )

    async def link(
        self, symbol: str, **roles: Instance | tuple[Instance, ...]
    ) -> None:
        self.row(
            symbol,
            InstanceBody(
                roles={
                    key: tuple(
                        row.instance_id
                        for row in (
                            value if isinstance(value, tuple) else (value,)
                        )
                    )
                    for key, value in roles.items()
                }
            ),
        )

    async def get(self, instance_id: str) -> Instance:
        if instance_id in self.revoked:
            raise PermissionError("Grant revoked")
        return self.rows[instance_id]

    async def open_case(self) -> OpenCase:
        case = await self.entity("Case", title="Instance")
        proceeding = await self.entity("Proceeding", procedure="recours")
        claimant = await self.entity("Party", name="A")
        respondent = await self.entity("Party", name="B")
        await self.link("CaseProceedings", source=case, target=proceeding)
        await self.link(
            "ProceedingClaimants", source=proceeding, target=claimant
        )
        await self.link(
            "ProceedingDefendants", source=proceeding, target=respondent
        )
        opened = OpenCase(
            case,
            proceeding,
            claimant,
            Owner(
                claimant="A",
                respondent="B",
                court="Tribunal",
                court_address="Siège",
            ),
            tuple(self.saved),
        )
        self.saved.clear()
        return opened


class Persistence(IsolatedAsyncioTestCase):
    async def test_reuse_reads_prior_rows_concurrently_without_reusing_permissions(
        self,
    ) -> None:
        class Reader(_Fixture):
            live = 0
            maximum = 0
            checks = 0

            async def get(self, instance_id: str) -> Instance:
                self.live += 1
                self.checks += 1
                self.maximum = max(self.maximum, self.live)
                try:
                    await asyncio.sleep(0)
                    return await super().get(instance_id)
                finally:
                    self.live -= 1

        store = Reader()
        opened = await store.open_case()
        history = History(Side.CITY, opened=opened)
        for _ in range(2):
            self.assertEqual(await history.write(opened, store, store), ())
        self.assertEqual(store.checks, len(opened.records) * 2)
        self.assertEqual(store.maximum, 4)
        store.revoked.add(opened.case.instance_id)
        with self.assertRaises(PermissionError):
            await history.write(opened, store, store)
        self.assertEqual(store.live, 0)
        self.assertFalse(store.saved)

    async def test_recipient_trigger_and_reauthorization(self) -> None:
        for failure in ("revocation", "revision", "other_tenant", "generation"):
            fixture = _Fixture()
            opened = await fixture.open_case()
            history = History(Side.CITY, opened=opened)
            due = _START + timedelta(days=7)
            act = Act(
                kind=Kind.DEMAND,
                at=_START,
                side=Side.CITY,
                name="report",
                text="Rapport",
                due=due,
            )
            history.advance(
                View(
                    side=Side.CITY,
                    revision=1,
                    now=_START,
                    acts=(act,),
                    documents={},
                    deadlines={"report": due},
                )
            )
            timeline, notice, review, link = await history.write(
                opened, fixture, fixture
            )
            self.assertEqual(
                notice.body.roles["recipient"], (opened.records[3].instance_id,)
            )
            self.assertEqual(
                link.body.roles["triggering_event"], (timeline.instance_id,)
            )
            self.assertEqual(link.body.roles["target"], (review.instance_id,))
            self.assertEqual(review.body.fields["candidate_date"], "2030-03-12")
            fixture.saved.clear()
            await history.write(opened, fixture, fixture)
            self.assertEqual(fixture.saved, [])
            with self.assertRaises(ValueError):
                await history.write(replace(opened), fixture, fixture)
            uid = timeline.instance_id
            if failure == "revocation":
                fixture.revoked.add(uid)
            elif failure == "revision":
                fixture.rows[uid] = timeline.model_copy(update={"revision": 2})
            elif failure == "other_tenant":
                fixture.rows[uid] = timeline.model_copy(
                    update={"tenant_id": "second"}
                )
            else:
                changed = timeline.definition.model_copy(
                    update={"generation": "f" * 32}
                )
                fixture.rows[uid] = timeline.model_copy(
                    update={"definition": changed}
                )
            with self.assertRaises(
                PermissionError if failure == "revocation" else ValueError
            ):
                await history.write(opened, fixture, fixture)
            self.assertEqual(fixture.saved, [])
            with self.assertRaises(ValueError):
                history.snapshot()
            with self.assertRaises(ValueError):
                await history.write(opened, fixture, fixture)

    async def test_mixed_generations_rejected_before_writing(self) -> None:
        fixture = _Fixture()
        opened = await fixture.open_case()
        claimant = opened.claimant
        pin = claimant.definition.model_copy(update={"generation": "7" * 32})
        fixture.rows[claimant.instance_id] = claimant.model_copy(
            update={"definition": pin}
        )
        mismatched = replace(opened, records=tuple(fixture.rows.values()))
        history = History(Side.CITY, opened=mismatched)
        with self.assertRaises(ValueError):
            await history.write(mismatched, fixture, fixture)
        self.assertEqual(fixture.saved, [])

    async def test_revocation_during_commit_fences_retry(self) -> None:
        fixture = _Fixture()
        opened = await fixture.open_case()
        history = History(Side.CITY, opened=opened)
        act = Act(
            kind=Kind.FORECAST,
            at=_START,
            hearing=_START + timedelta(days=4),
            possible_at=_START + timedelta(days=1),
            text="Prévision",
        )
        history.advance(
            View(
                side=Side.CITY,
                revision=1,
                now=_START,
                acts=(act,),
                documents={},
                deadlines={},
                forecast=act.hearing,
                possible_at=act.possible_at,
            )
        )
        fixture.revoked.add(str(UUID(int=len(fixture.rows) + 1)))
        with self.assertRaises(PermissionError):
            await history.write(opened, fixture, fixture)
        self.assertEqual(len(fixture.saved), 2)
        fixture.revoked.clear()
        fixture.saved.clear()
        with self.assertRaises(ValueError):
            await history.write(opened, fixture, fixture)
        self.assertEqual(fixture.saved, [])


if __name__ == "__main__":
    main()
