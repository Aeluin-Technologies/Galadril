"""Private-schedule independent regressions for the post-closure protocol."""

import unittest
from datetime import datetime, timedelta

from valdorne_court import Kind, Side
from valdorne_incidents import Event31, IncidentCourt, Route, Scenario31

FIRST = datetime.fromisoformat("2027-01-01T10:00:00+01:00")
CITY = Side.CITY
APPLICANT = Side.CLAIMANT


def day(n: int) -> datetime:
    return FIRST + timedelta(days=n)


def forecast(n: int, possible: int) -> Event31:
    return Event31(
        at=day(n),
        kind=Kind.FORECAST,
        possible_at=day(possible),
        hearing=day(45),
        text="Audience envisagée",
    )


def order(n: int) -> Event31:
    return Event31(at=day(n), kind=Kind.ORDER, text="Ordonnance")


def replay(*events: Event31) -> IncidentCourt:
    return IncidentCourt.from_json(Scenario31(events=events).model_dump_json())


def after_reopening(*events: Event31) -> IncidentCourt:
    return replay(
        forecast(0, 1),
        order(2),
        Event31(at=day(3), kind=Kind.REOPEN, text="Réouverture"),
        *events,
    )


def scoped(n: int, kind: Kind, route: Route = Route.LIMITED) -> Event31:
    side = CITY if route == Route.LIMITED else APPLICANT
    return Event31(
        at=day(n),
        kind=kind,
        name=route.value,
        side=side if kind != Kind.COMMUNICATE else None,
        route=route,
        due=day(n + 5) if kind == Kind.DEMAND else None,
        text="Éléments ciblés",
    )


class IncidentTests(unittest.TestCase):
    def test_notice_required_again_even_after_response_deadline(self) -> None:
        for clock in (10, 20, 30):
            for closing in (
                order(clock),
                Event31(
                    at=day(clock),
                    kind=Kind.HEARING,
                    due=day(clock),
                    hearing=day(45),
                    text="Avis",
                ),
            ):
                with self.assertRaises(ValueError):
                    after_reopening(closing).advance(day(clock))
                court = after_reopening(forecast(5, 9), closing)
                court.advance(day(clock))
                self.assertEqual(court.view(CITY).closed_at, day(clock))
                self.assertTrue(court.status(APPLICANT).renewed_notice)

    def test_notice_alone_never_cuts_short_a_reply_window(self) -> None:
        for closing in (6, 9, 10, 11):
            court = after_reopening(
                forecast(4, 8),
                Event31(
                    at=day(5),
                    kind=Kind.DEMAND,
                    side=CITY,
                    name="other",
                    due=day(10),
                    text="Réponse",
                ),
                order(closing),
            )
            if closing <= 10:
                with self.assertRaises(ValueError):
                    court.advance(day(closing))
            else:
                court.advance(day(closing))
                self.assertEqual(court.view(CITY).closed_at, day(closing))

    def test_early_reply_does_not_replace_the_notified_date(self) -> None:
        court = after_reopening(
            forecast(4, 5),
            Event31(
                at=day(6),
                kind=Kind.DEMAND,
                side=CITY,
                name="other",
                due=day(15),
                text="Réponse",
            ),
            Event31(at=day(7), kind=Kind.FILE, side=CITY, name="other"),
            order(9),
        )
        court.advance(day(7))
        court.submit(CITY, "other", "d" * 64)
        self.assertNotIn("other", court.view(CITY).deadlines)
        with self.assertRaises(ValueError):
            court.advance(day(9))

    def test_limited_request_requires_an_order_and_is_not_general(self) -> None:
        request = scoped(4, Kind.DEMAND)
        with self.assertRaises(ValueError):
            replay(request, order(20)).advance(day(4))
        court = replay(
            forecast(0, 1),
            order(2),
            request,
            scoped(5, Kind.FILE),
            Event31(
                at=day(6),
                kind=Kind.FILE,
                side=CITY,
                name="separate",
                material=True,
                unavailable=True,
            ),
            scoped(7, Kind.COMMUNICATE),
            scoped(8, Kind.DEMAND, Route.COMMENTS),
            Event31(
                at=day(9),
                kind=Kind.COMMUNICATE,
                name="separate",
                text="Hors champ",
            ),
        )
        court.advance(day(5))
        self.assertEqual(court.status(CITY).scope, "limited")
        self.assertEqual(court.status(APPLICANT).scope, "closed")
        with self.assertRaises(ValueError):
            court.submit(APPLICANT, "limited", "d" * 64)
        court.submit(CITY, "limited", "a" * 64)
        court.advance(day(6))
        court.submit(CITY, "separate", "b" * 64)
        self.assertNotIn("limited", court.view(APPLICANT).documents)
        court.advance(day(8))
        self.assertEqual(court.status(APPLICANT).scope, "limited")
        self.assertEqual(court.status(APPLICANT).reply_until, day(13))
        self.assertEqual(court.view(APPLICANT).documents, {"limited": "a" * 64})
        self.assertEqual(court.view(APPLICANT).closed_at, day(2))
        with self.assertRaises(ValueError):
            court.advance(day(9))

    def test_regularization_deadline_normal_route(self) -> None:
        for days in range(12, 18):
            request = Event31(
                at=day(0),
                kind=Kind.DEMAND,
                name="authority",
                route=Route.AUTHORITY,
                side=APPLICANT,
                due=day(days),
                text="Justifier du pouvoir. À défaut, rejet possible.",
            )
            court = replay(request)
            if days < 15:
                with self.assertRaises(ValueError):
                    court.advance(day(0))
            else:
                court.advance(day(0))
                self.assertEqual(
                    court.view(APPLICANT).deadlines, {"authority": day(days)}
                )
                self.assertEqual(court.view(CITY).deadlines, {})
                self.assertFalse(court.status(APPLICANT).authority_receipt)

    def test_comments_without_communicated_evidence_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            replay(
                forecast(0, 1),
                order(2),
                scoped(4, Kind.DEMAND),
                scoped(5, Kind.DEMAND, Route.COMMENTS),
            ).advance(day(5))

    def test_initial_month_route_survives_without_a_separate_forecast(
        self,
    ) -> None:
        call = Event31(
            kind=Kind.DEMAND,
            at=day(0),
            due=day(1),
            brief=True,
            name="response",
            side=CITY,
            text="Mémoire",
        )
        reminder = Event31(
            kind=Kind.REMINDER,
            at=day(2),
            due=day(3),
            name="response",
            side=CITY,
            text="Mise en demeure",
            hearing=day(60),
            warnings=True,
            reproduced=("R613-1.3", "R613-2.3"),
        )
        for last in (
            order(35),
            Event31(
                at=day(35),
                kind=Kind.HEARING,
                due=day(35),
                hearing=day(60),
                text="Avis",
            ),
        ):
            court = replay(call, reminder, last)
            court.advance(day(35))
            self.assertEqual(court.view(CITY).closed_at, day(35))
            self.assertFalse(court.status(CITY).renewed_notice)
            self.assertTrue(
                court.facts_admitted(claimant_fact=True, contradicted=False)
            )

    def test_postponement_cannot_certify_a_renewed_notice(self) -> None:
        court = after_reopening(
            forecast(4, 6),
            Event31(
                kind=Kind.POSTPONE, at=day(5), hearing=day(55), text="Report"
            ),
            order(7),
        )
        court.advance(day(5))
        self.assertFalse(court.status(CITY).renewed_notice)
        with self.assertRaises(ValueError):
            court.advance(day(7))


if __name__ == "__main__":
    unittest.main()
