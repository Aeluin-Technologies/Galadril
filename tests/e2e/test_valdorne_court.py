"""Synthetic court tests. Private schedules and party records stay out of runfiles."""

import hashlib
import unittest
from datetime import datetime, timedelta

from valdorne_court import Court, Event, Kind, Scenario, Side

START = datetime.fromisoformat("2027-01-05T10:00:00+01:00")
CITY = Side.CITY
CLAIMANT = Side.CLAIMANT
DIGEST = hashlib.sha256(b"synthetic bundle").hexdigest()


def day(index: int) -> datetime:
    return START + timedelta(days=index)


def docket(*events: Event) -> Court:
    return Court.from_json(Scenario(events=events).model_dump_json())


def filing(index: int, name: str = "bundle") -> Event:
    return Event(at=day(index), kind=Kind.FILE, name=name, side=CITY)


def ordinary() -> Event:
    return Event(at=START, kind=Kind.ORDER, due=day(16), text="Ordonnance")


def served(index: int, name: str = "bundle") -> Event:
    return Event(at=day(index), kind=Kind.COMMUNICATE, name=name, text="Envoi")


def demand() -> Event:
    return Event(
        at=START,
        kind=Kind.DEMAND,
        name="defence",
        side=CITY,
        due=day(1),
        text="Produire un mémoire",
        brief=True,
    )


def reminder() -> Event:
    return Event(
        at=day(2),
        kind=Kind.REMINDER,
        name="defence",
        side=CITY,
        due=day(3),
        hearing=day(56),
        text="Mise en demeure",
        warnings=True,
        reproduced=("R613-1.3", "R613-2.3"),
    )


class CourtTests(unittest.TestCase):
    def test_controller_cannot_bypass_service_or_forge_provenance(self) -> None:
        court = docket(filing(0), served(2))
        with self.assertRaises(ValueError):
            court.advance(day(1))
        court.advance(START)
        for side, name, digest in (
            (CLAIMANT, "bundle", DIGEST),
            (CITY, "other", DIGEST),
            (CITY, "bundle", "not-a-digest"),
        ):
            with self.assertRaises(ValueError):
                court.submit(side, name, digest)
        court.submit(CITY, "bundle", DIGEST)
        with self.assertRaises(ValueError):
            court.submit(CITY, "bundle", DIGEST)
        self.assertEqual(court.view(CITY).documents, {"bundle": DIGEST})
        court.view(CITY).documents.clear()
        court.advance(day(1))
        self.assertNotIn(DIGEST, court.view(CLAIMANT).model_dump_json())
        self.assertEqual(court.view(CLAIMANT).revision, 0)
        court.advance(day(2))
        self.assertEqual(court.view(CLAIMANT).documents, {"bundle": DIGEST})
        with self.assertRaises(ValueError):
            court.advance(START)
        with self.assertRaises(ValueError):
            court.advance(START.replace(tzinfo=None))

    def test_future_suffix_does_not_change_any_visible_prefix(self) -> None:
        for index in range(1, 21):
            a = docket(demand(), filing(index, "secret"))
            b = docket(demand(), filing(index + 1, "another"))
            for court in (a, b):
                court.advance(day(index) - timedelta(seconds=1))
            for side in Side:
                self.assertEqual(a.view(side), b.view(side))
            self.assertEqual(a.view(CLAIMANT).deadlines, {})
            self.assertEqual(a.view(CITY).deadlines, {"defence": day(1)})

    def test_default_is_not_an_order_or_a_finding_of_law(self) -> None:
        immediate = Event(at=day(35), kind=Kind.ORDER, text="Clôture immédiate")
        court = docket(demand(), reminder(), immediate)
        court.advance(day(34))
        self.assertIsNone(court.view(CITY).closed_at)
        self.assertIsNone(court.view(CITY).hearing)
        self.assertEqual(court.view(CITY).deadlines["defence"], day(3))
        court.advance(day(35))
        self.assertEqual(court.view(CLAIMANT).closed_at, day(35))
        with self.assertRaises(ValueError):
            docket(
                demand(),
                reminder(),
                immediate.model_copy(update={"at": day(34)}),
            ).advance(day(34))
        with self.assertRaises(ValueError):
            docket(
                demand(),
                reminder().model_copy(update={"warnings": False}),
                immediate,
            ).advance(day(35))
        answered = docket(
            demand(),
            reminder(),
            filing(3, "defence"),
            served(5, "defence"),
            immediate,
        )
        answered.advance(day(3))
        answered.submit(CITY, "defence", DIGEST)
        with self.assertRaises(ValueError):
            answered.advance(day(35))

    def test_forecast_does_not_summon_or_close(self) -> None:
        forecast = Event(
            at=START,
            kind=Kind.FORECAST,
            hearing=day(20),
            possible_at=day(4),
            text="Audience envisagée",
        )
        order = Event(at=day(5), kind=Kind.ORDER, text="Clôture")
        court = docket(forecast, order)
        court.advance(day(4))
        view = court.view(CITY)
        self.assertEqual(view.forecast, day(20))
        self.assertIsNone(view.hearing)
        self.assertIsNone(view.closed_at)
        self.assertIsNone(view.close_at)
        court.advance(day(5))
        self.assertEqual(court.view(CITY).closed_at, day(5))

    def test_late_material_quarantined_until_reopening_and_service(
        self,
    ) -> None:
        forecast = Event(
            at=day(1),
            kind=Kind.FORECAST,
            hearing=day(25),
            possible_at=day(15),
            text="Audience envisagée",
        )
        postponement = Event(
            at=day(17), kind=Kind.POSTPONE, hearing=day(60), text="Report"
        )
        disclosure = Event(at=day(19), kind=Kind.REOPEN, text="Réouverture")
        events = (ordinary(), forecast, postponement, filing(18))
        court = docket(*events, disclosure, served(20))
        court.advance(day(17))
        self.assertEqual(court.view(CITY).closed_at, day(16))
        self.assertEqual(court.view(CITY).forecast, day(60))
        court.advance(day(18))
        court.submit(CITY, "bundle", DIGEST)
        self.assertTrue(
            court.must_reopen("bundle", unavailable=True, material=True)
        )
        self.assertFalse(
            court.must_reopen("bundle", unavailable=False, material=True)
        )
        self.assertFalse(
            court.must_reopen("bundle", unavailable=True, material=False)
        )
        self.assertEqual(court.view(CLAIMANT).documents, {})
        court.advance(day(19))
        self.assertIsNone(court.view(CLAIMANT).closed_at)
        self.assertEqual(court.view(CLAIMANT).documents, {})
        court.advance(day(20))
        self.assertEqual(court.view(CLAIMANT).documents["bundle"], DIGEST)
        invalid = docket(*events, served(19))
        invalid.advance(day(18))
        invalid.submit(CITY, "bundle", DIGEST)
        with self.assertRaises(ValueError):
            invalid.advance(day(19))

    def test_ordinary_intervals_and_no_order_fallback(self) -> None:
        for days in range(1, 19):
            order = ordinary().model_copy(update={"due": day(days)})
            notice = Event(
                at=START, kind=Kind.HEARING, hearing=day(days), text="Avis"
            )
            if days < 15:
                with self.assertRaises(ValueError):
                    docket(order).advance(START)
            else:
                court = docket(order)
                court.advance(day(days))
                self.assertEqual(court.view(CITY).closed_at, day(days))
            if days < 7:
                with self.assertRaises(ValueError):
                    docket(notice).advance(START)
            else:
                court = docket(notice)
                boundary = day(days - 3).replace(hour=0)
                court.advance(boundary - timedelta(seconds=1))
                self.assertIsNone(court.view(CITY).closed_at)
                court.advance(boundary)
                self.assertEqual(court.view(CITY).closed_at, boundary)

    def test_immediate_hearing_notice_requires_a_ground(self) -> None:
        notice = Event(
            at=day(35),
            kind=Kind.HEARING,
            due=day(35),
            hearing=day(56),
            text="Avis de clôture immédiate",
        )
        with self.assertRaises(ValueError):
            docket(notice).advance(day(35))
        court = docket(demand(), reminder(), notice)
        court.advance(day(35))
        self.assertEqual(court.view(CITY).closed_at, day(35))
        self.assertEqual(court.view(CITY).hearing, day(56))

    def test_determinative_unavailable_production_blocks_progress_to_hearing(
        self,
    ) -> None:
        late = filing(18).model_copy(
            update={"unavailable": True, "material": True}
        )
        notice = Event(
            at=day(20), kind=Kind.HEARING, hearing=day(56), text="Avis"
        )
        court = docket(ordinary(), late, notice)
        court.advance(day(18))
        court.submit(CITY, "bundle", DIGEST)
        self.assertNotIn("unavailable", court.view(CITY).model_dump_json())
        self.assertNotIn("material", court.view(CLAIMANT).model_dump_json())
        with self.assertRaises(ValueError):
            court.advance(day(20))
        self.assertIsNone(court.view(CITY).hearing)

    def test_official_issue_does_not_reopen_the_whole_inquiry(self) -> None:
        issue = Event(
            at=day(17),
            kind=Kind.ISSUE,
            name="observations",
            due=day(20),
            text="Question soulevée d’office",
        )
        court = docket(ordinary(), issue)
        court.advance(day(17))
        for side in Side:
            self.assertEqual(
                court.view(side).deadlines["observations"], day(20)
            )
            self.assertEqual(court.view(side).closed_at, day(16))


class SafeguardTests(unittest.TestCase):
    def test_month_route_requires_both_reproductions_and_a_brief(self) -> None:
        end = Event(at=day(35), kind=Kind.ORDER, text="Ordonnance")
        for notices in (
            (),
            ("R613-1.3",),
            ("R613-2.3",),
            ("R613-1.3", "R613-1.3"),
        ):
            with self.assertRaises(ValueError):
                docket(
                    demand(),
                    reminder().model_copy(update={"reproduced": notices}),
                    end,
                ).advance(day(35))
        for kind in (False, None):
            with self.assertRaises(ValueError):
                docket(
                    demand().model_copy(update={"brief": kind}), reminder(), end
                ).advance(day(35))
        simple = reminder().model_copy(
            update={"hearing": None, "reproduced": (), "warnings": False}
        )
        ordinary = docket(demand(), simple, end)
        ordinary.advance(day(34))
        self.assertEqual(ordinary.view(CLAIMANT).acts, ())
        with self.assertRaises(ValueError):
            ordinary.advance(day(35))
        special = docket(demand(), reminder(), end)
        special.advance(day(34))
        other = special.view(CLAIMANT)
        self.assertEqual(other.acts[-1].kind, Kind.INFORMATION)
        self.assertFalse(other.deadlines)
        self.assertIsNone(other.hearing)
        self.assertIsNone(other.possible_at)
        special.advance(day(35))
        self.assertEqual(special.view(CITY).closed_at, day(35))

    def test_calendar_month_is_strict_and_runs_from_the_assigned_deadline(
        self,
    ) -> None:
        for year in (2027, 2028):
            due = START.replace(year=year, month=1, day=31)
            boundary = due.replace(month=2, day=28 if year == 2027 else 29)
            for seconds in (-1, 0, 1):
                at = boundary + timedelta(seconds=seconds)
                events = (
                    demand(),
                    reminder().model_copy(
                        update={"due": due, "hearing": due + timedelta(days=80)}
                    ),
                    Event(kind=Kind.ORDER, at=at, text="Ordonnance"),
                )
                court = docket(*events)
                if seconds > 0:
                    court.advance(at)
                    self.assertEqual(court.view(CITY).closed_at, at)
                else:
                    with self.assertRaises(ValueError):
                        court.advance(at)

    def test_prior_notice_is_not_reactivated_by_postponement_or_reopening(
        self,
    ) -> None:
        order = Event(kind=Kind.ORDER, at=day(35), text="Ordonnance")
        later = order.model_copy(update={"at": day(40)})
        reopened = Event(kind=Kind.REOPEN, at=day(36), text="Réouverture")
        for extra in (
            (),
            (
                Event(
                    kind=Kind.POSTPONE,
                    at=day(37),
                    text="Report",
                    hearing=day(75),
                    possible_at=day(39),
                ),
            ),
        ):
            with self.assertRaises(ValueError):
                docket(
                    demand(), reminder(), order, reopened, *extra, later
                ).advance(day(40))

    def test_independent_forecast_waits_for_every_window_even_after_reply(
        self,
    ) -> None:
        forecast = Event(
            kind=Kind.FORECAST,
            at=day(1),
            possible_at=day(4),
            hearing=day(60),
            text="Audience envisagée",
        )
        request = demand().model_copy(update={"due": day(10)})
        for early in (False, True):
            for delay in (5, 10, 11):
                events = (
                    (filing(3, "defence").model_copy(update={"brief": True}),)
                    if early
                    else ()
                )
                end = Event(kind=Kind.ORDER, at=day(delay), text="Ordonnance")
                court = docket(request, forecast, *events, end)
                if early:
                    court.advance(day(3))
                    court.submit(CITY, "defence", DIGEST)
                if delay <= 10:
                    with self.assertRaises(ValueError):
                        court.advance(day(delay))
                else:
                    court.advance(day(delay))
                    self.assertEqual(court.view(CITY).closed_at, day(delay))
        docket(
            forecast, Event(kind=Kind.ORDER, at=day(4), text="Ordonnance")
        ).advance(day(4))

    def test_only_uncontradicted_facts_can_be_deemed_admitted(self) -> None:
        end = Event(at=day(35), kind=Kind.ORDER, text="Ordonnance")
        for brief in (True, False, None):
            item = filing(10, "another").model_copy(update={"brief": brief})
            closing = Event(
                kind=Kind.FORECAST,
                at=day(12),
                hearing=day(56),
                possible_at=day(21),
                text="Audience envisagée",
            )
            court = docket(demand(), reminder(), item, closing, end)
            court.advance(day(10))
            court.submit(CITY, item.name, DIGEST)
            self.assertFalse(
                court.facts_admitted(claimant_fact=True, contradicted=False)
            )
            court.advance(day(35))
            for fact in (True, False):
                for contrary in (True, False):
                    self.assertEqual(
                        court.facts_admitted(
                            claimant_fact=fact, contradicted=contrary
                        ),
                        brief is False and fact and not contrary,
                    )

    def test_urgent_notice_waits_for_actual_hearing(self) -> None:
        for represented in (False, True):
            notice = Event(
                kind=Kind.HEARING,
                at=START,
                hearing=day(2),
                text="Avis",
                urgent_decision=True,
            )
            court = docket(notice)
            court.advance(day(2))
            self.assertIsNone(court.view(CITY).closed_at)
            with self.assertRaises(ValueError):
                court.finish_urgent_hearing(
                    represented=represented,
                    oral_observations_completed=not represented,
                )
            court.finish_urgent_hearing(
                represented=represented, oral_observations_completed=represented
            )
            self.assertEqual(court.view(CITY).closed_at, day(2))
        with self.assertRaises(ValueError):
            docket(notice.model_copy(update={"hearing": day(1)})).advance(START)

    def test_force_majeure_restarts_the_month_only_once(self) -> None:
        extra = reminder().model_copy(
            update={"at": day(4), "due": day(8), "force_majeure": True}
        )
        with self.assertRaises(ValueError):
            docket(
                demand(),
                reminder(),
                extra.model_copy(update={"force_majeure": False}),
            ).advance(day(4))
        with self.assertRaises(ValueError):
            docket(
                demand(),
                reminder(),
                extra,
                extra.model_copy(update={"at": day(9), "due": day(11)}),
            ).advance(day(9))
        with self.assertRaises(ValueError):
            docket(
                demand(),
                reminder(),
                extra,
                Event(at=day(35), kind=Kind.ORDER, text="Ordonnance"),
            ).advance(day(35))

    def test_notice_dispatch_is_distinct_from_verified_annexes(self) -> None:
        notice = Event(
            at=START, kind=Kind.HEARING, hearing=day(10), text="Avis"
        )
        court = docket(notice)
        court.advance(START)
        self.assertIn("trois jours francs", court.view(CITY).acts[-1].text)
        self.assertFalse(court.hearing_notice_complete())
        for refs in ((), ("R731-3",), ("R732-1-1",), ("R731-3", "R732-1-1")):
            item = notice.model_copy(
                update={
                    "reproduced": refs,
                    "rapporteur_access": "Greffe du tribunal",
                }
            )
            court = docket(item)
            court.advance(START)
            self.assertEqual(court.hearing_notice_complete(), len(refs) == 2)

    def test_answer_after_ordered_term_before_closure_prevents_factual_default(
        self,
    ) -> None:
        reminder_only = reminder().model_copy(
            update={"reproduced": (), "warnings": False, "hearing": None}
        )
        answer = filing(8, "defence").model_copy(update={"brief": True})
        order = Event(kind=Kind.ORDER, at=day(9), due=day(25), text="Clôture")
        court = docket(demand(), reminder_only, answer, order)
        court.advance(day(8))
        court.submit(CITY, "defence", DIGEST)
        court.advance(day(25))
        self.assertFalse(
            court.facts_admitted(claimant_fact=True, contradicted=False)
        )
        absent = docket(demand(), reminder_only, order)
        absent.advance(day(25))
        self.assertTrue(
            absent.facts_admitted(claimant_fact=True, contradicted=False)
        )

    def test_reopening_with_late_defence_requires_reassessment(self) -> None:
        prior = Event(kind=Kind.ORDER, at=day(35), text="Ordonnance")
        late = filing(36, "defence").model_copy(update={"brief": True})
        reopened = Event(kind=Kind.REOPEN, at=day(37), text="Réouverture")
        new = Event(
            kind=Kind.ORDER, at=day(39), due=day(55), text="Nouvelle clôture"
        )
        court = docket(
            demand(),
            reminder(),
            prior,
            late,
            reopened,
            served(38, "defence"),
            new,
        )
        court.advance(day(36))
        court.submit(CITY, "defence", DIGEST)
        self.assertTrue(
            court.facts_admitted(claimant_fact=True, contradicted=False)
        )
        court.advance(day(55))
        self.assertFalse(
            court.facts_admitted(claimant_fact=True, contradicted=False)
        )


if __name__ == "__main__":
    unittest.main()
