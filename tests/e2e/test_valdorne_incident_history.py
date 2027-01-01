"""Public-only projections of supplementary incidents, without cabinet fixtures."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest import TestCase, main

from valdorne_court import Act, Kind, Side, View
from valdorne_exchange import Bundle, Exchange
from valdorne_incident_history import IncidentHistory
from valdorne_incidents import IncidentStatus

_NOW = datetime(2031, 2, 1, 12, tzinfo=UTC)


def _status(view: View) -> IncidentStatus:
    return IncidentStatus(
        side=view.side,
        revision=view.revision,
        scope="closed",
        limited_to=None,
        renewed_notice=False,
        reply_until=None,
        authority_receipt=False,
    )


def _exchange() -> Exchange:
    return Exchange(
        {s: Bundle.freeze({"private": s.value.encode()}) for s in Side},
        historical=frozenset(
            Bundle.freeze(packet).digest()
            for packet in (
                {"annex.pdf": b"original"},
                {"response.pdf": b"response"},
                {"annex.pdf": b"original", "simulation.txt": b"test only"},
                {"other.pdf": b"unserved"},
            )
        ),
    )


def _view(side: Side) -> View:
    return View(
        side=side,
        now=_NOW,
        revision=1,
        acts=(Act(kind=Kind.CLOSE, at=_NOW, text="Clôture"),),
        closed_at=_NOW,
        close_at=_NOW,
        documents={},
        deadlines={},
    )


class ScopedHistory(TestCase):
    def test_scoped_inspection_does_not_disclose_a_private_deposit(
        self,
    ) -> None:
        channel = _exchange()
        digest = channel.deposit(
            "annex", Bundle.freeze({"annex.pdf": b"original"})
        )
        for side in Side:
            history = IncidentHistory(side)
            view = _view(side)
            step = history.advance(view, _status(view), channel)
            self.assertNotIn(digest, step.model_dump_json())
            self.assertNotIn("private", step.model_dump_json())
            self.assertEqual(step.public_files, ())
            self.assertEqual(
                history.advance(view, _status(view), channel).entries, ()
            )

    def test_mismatched_selector_revision_and_silent_reopening_fail(
        self,
    ) -> None:
        view = _view(Side.CITY)
        history = IncidentHistory(view.side)
        channel = _exchange()
        initial = history.advance(view, _status(view), channel)
        for override in (
            {"scope": "open"},
            {"side": Side.CLAIMANT},
            {"revision": 2},
            {"authority_receipt": True},
        ):
            with self.assertRaises(ValueError):
                history.advance(
                    view, _status(view).model_copy(update=override), channel
                )
            self.assertEqual(history.snapshot(), initial)

    def test_limited_scope_retains_closure_and_exact_deadline(self) -> None:
        view = _view(Side.CITY)
        history = IncidentHistory(view.side)
        channel = _exchange()
        history.advance(view, _status(view), channel)
        due = _NOW + timedelta(days=4)
        demand = Act(
            kind=Kind.DEMAND,
            side=view.side,
            at=_NOW + timedelta(minutes=3),
            text="Pièce ciblée",
            name="annex",
            due=due,
        )
        changed = view.model_copy(
            update={
                "acts": (*view.acts, demand),
                "revision": 2,
                "now": demand.at,
                "deadlines": {"annex": due},
            }
        )
        limited = _status(changed).model_copy(
            update={"scope": "limited", "limited_to": "annex"}
        )
        step = history.advance(changed, limited, channel)
        self.assertEqual(step.incident.scope, "limited")
        self.assertEqual(step.notice_terms["annex"], due)
        digest = channel.deposit(
            "annex", Bundle.freeze({"response.pdf": b"response"})
        )
        receipt = Act(
            kind=Kind.FILE,
            side=view.side,
            at=_NOW + timedelta(days=1),
            text="Réponse",
            name="annex",
        )
        complete = changed.model_copy(
            update={
                "revision": 3,
                "now": receipt.at,
                "acts": (*changed.acts, receipt),
                "documents": {"annex": digest},
                "deadlines": dict[str, datetime](),
            }
        )
        filed = history.advance(
            complete, limited.model_copy(update={"revision": 3}), channel
        )
        self.assertIsNone(filed.entries[0].deadlines[0].candidate_date)
        self.assertEqual(filed.notice_terms["annex"], due)
        self.assertEqual(
            step.entries[0].deadlines[0].candidate_date, due.date().isoformat()
        )
        self.assertEqual(
            [
                x.after
                for x in step.entries[0].changes
                if x.key == "incident/scope"
            ],
            ["limited"],
        )
        self.assertFalse(
            any(c.key == "closed_at" for c in step.entries[0].changes)
        )

    def test_scoped_packet_rechecks_digest_and_incremental_access(self) -> None:
        channel = _exchange()
        digest = channel.deposit(
            "annex",
            Bundle.freeze(
                {"annex.pdf": b"original", "simulation.txt": b"test only"}
            ),
        )
        for side in Side:
            history = IncidentHistory(side)
            act = Act(
                kind=Kind.COMMUNICATE,
                at=_NOW,
                name="annex",
                text="Notification",
            )
            view = View(
                side=side,
                now=_NOW,
                revision=1,
                acts=(act,),
                documents={"annex": digest},
                deadlines={},
            )
            opening = _status(view).model_copy(update={"scope": "open"})
            for wrong in ("0" * 64, "7" * 64):
                with self.assertRaises(ValueError):
                    history.advance(
                        view.model_copy(update={"documents": {"annex": wrong}}),
                        opening,
                        channel,
                    )
            step = history.advance(view, opening, channel)
            self.assertEqual(
                [x.path for x in step.public_files], ["annex/annex.pdf"]
            )
            self.assertEqual(
                step.public_files[0].sha256, sha256(b"original").hexdigest()
            )
            self.assertNotIn("simulation.txt", step.model_dump_json())
            self.assertEqual(step.grounds, "pending")
            self.assertEqual(
                history.advance(view, opening, channel).public_files, ()
            )
            self.assertEqual(history.snapshot(), step)
            with self.assertRaises(ValueError):
                history.advance(
                    view.model_copy(update={"documents": dict[str, str]()}),
                    opening,
                    channel,
                )

    def test_targeted_deadline_does_not_open_unrelated_evidence(self) -> None:
        channel = _exchange()
        digest = channel.deposit(
            "evidence", Bundle.freeze({"other.pdf": b"unserved"})
        )
        for side in Side:
            history = IncidentHistory(side)
            view = _view(side)
            history.advance(view, _status(view), channel)
            due = _NOW + timedelta(days=2)
            act = Act(
                kind=Kind.DEMAND,
                side=side,
                name="notes",
                text="Observations",
                due=due,
                at=_NOW + timedelta(hours=1),
            )
            now = view.model_copy(
                update={
                    "acts": (*view.acts, act),
                    "now": act.at,
                    "revision": 2,
                    "deadlines": {"notes": due},
                }
            )
            status = _status(now).model_copy(
                update={
                    "scope": "limited",
                    "limited_to": "question",
                    "reply_until": due,
                }
            )
            with self.assertRaises(ValueError):
                history.advance(
                    now.model_copy(update={"documents": {"evidence": digest}}),
                    status,
                    channel,
                )
            self.assertEqual(
                history.advance(now, status, channel).public_files, ()
            )


if __name__ == "__main__":
    main()
