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


if __name__ == "__main__":
    unittest.main()
