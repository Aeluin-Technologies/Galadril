"""Opening signals remain opt-in, bounded, encrypted and account-authorized."""

import asyncio
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import httpx
from galadril_plugins.utils.mime import compose_reply
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    DraftInput,
    Principal,
    ResponseProfile,
)
from galadril_plugins.utils.store import MailError, MailStore
from galadril_plugins.utils.tracking import OpenTracking
from pydantic import JsonValue, SecretStr, TypeAdapter, ValidationError

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)


class TrackingProfileTest(unittest.TestCase):
    def test_tracked_reply_profile_checks_senders_and_signature_fields(
        self,
    ) -> None:
        profile = ResponseProfile(
            model="local",
            track_opens=True,
            allowed_senders=("sender@example.org",),
            signature="From {{ sender }}",
        )
        self.assertEqual(profile.allowed_senders, ("sender@example.org",))
        self.assertEqual(profile.signature, "From {{ sender }}")
        for invalid in (
            {"allowed_senders": ["not a mailbox"]},
            {"signature": "{{ unsupported_field }}"},
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(ValidationError),
            ):
                ResponseProfile.model_validate(
                    {"model": "local", "track_opens": True, **invalid}
                )


class OpeningTrackingTest(unittest.TestCase):
    def test_private_capture_and_human_history_have_distinct_authority(
        self,
    ) -> None:
        from galadril_plugins.utils.service import MailService, create_app
        from galadril_plugins.utils.transport import MailTransport

        async def run() -> None:
            service = MailService(
                self.store,
                MailTransport(()),
                "k" * 40,
                "http://scribe",
                {},
                tracking_origin="https://mail.example.org",
                tracking_key="t" * 40,
            )
            draft = self.draft()
            self.approve_and_claim(draft)
            token = self.pixel_token(draft)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(service)),
                base_url="http://email",
            ) as client:
                signal = {"token": token, "ip": "203.0.113.7"}
                self.assertEqual(
                    (
                        await client.post("/tracking/open", json=signal)
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    (
                        await client.post(
                            "/tracking/open",
                            json=signal,
                            headers={"x-email-tracking-key": "t" * 40},
                        )
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    (
                        await client.post(
                            "/tracking/open",
                            json=signal,
                            headers={"x-utils-key": "k" * 40},
                        )
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    (
                        await client.post(
                            "/operation",
                            json={"operation": "tracking_status"},
                            headers={"x-utils-key": "t" * 40},
                        )
                    ).status_code,
                    403,
                )
                headers = {
                    "x-utils-key": "k" * 40,
                    "x-utils-tenant": self.owner.tenant,
                    "x-utils-user": self.owner.user,
                }
                operation = {
                    "operation": "opens",
                    "account": self.account,
                    "draft": draft,
                }
                result = await client.post(
                    "/operation", json=operation, headers=headers
                )
                self.assertEqual(result.status_code, 200)
                payload = _JSON.validate_json(result.content)
                self.assertEqual(
                    json_at(payload, "items", 0, "ip", expected=str),
                    "203.0.113.7",
                )
                self.assertEqual(
                    (
                        await client.post(
                            "/operation",
                            json=operation,
                            headers={**headers, "x-utils-delegated": "true"},
                        )
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    (
                        await client.post(
                            "/operation",
                            json=operation,
                            headers={**headers, "x-utils-user": "other"},
                        )
                    ).status_code,
                    403,
                )
                result = await client.post(
                    "/operation",
                    json={
                        "operation": "save_draft",
                        "account": self.account,
                        "content": {
                            "track_opens": True,
                            "to": ["recipient@example.org"],
                            "subject": "Draft",
                            "body": "Hello",
                        },
                    },
                    headers={**headers, "x-utils-delegated": "true"},
                )
                self.assertEqual(result.status_code, 403)

        asyncio.run(run())

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = MailStore(
            Path(self.directory.name) / "mail.db", {"one": b"k" * 32}, "one"
        )
        self.owner = Principal(tenant="tenant", user="owner")
        self.other = Principal(tenant="tenant", user="other")
        mailbox = self.store.create(
            self.owner,
            ConnectionInput(
                name="Mailbox",
                address="owner@example.org",
                imap_host="imap.example.org",
                smtp_host="smtp.example.org",
            ),
            Credentials(username="owner", password=SecretStr("private")),
        )
        self.account = json_at(mailbox, "id", expected=str)
        self.tracking = OpenTracking(self.store, "https://mail.example.org")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def draft(self, tracked: bool = True) -> str:
        saved = self.store.save_draft(
            self.owner,
            self.account,
            None,
            None,
            DraftInput(
                to=("recipient@example.org",),
                subject="Review",
                body="Hello",
                track_opens=tracked,
            ),
        )
        return json_at(saved, "id", expected=str)

    def approve_and_claim(self, draft: str) -> DraftInput:
        self.store.approve(self.owner, self.account, draft, 1)
        return self.store.claim_send(self.owner, self.account, draft, 1)

    def pixel_url(self, draft: str) -> str:
        url = self.tracking.prepare(self.owner, self.account, draft)
        if url is None:
            self.fail(
                "An approved, claimed and opted-in draft requires a pixel"
            )
        return url

    def pixel_token(self, draft: str) -> str:
        return self.pixel_url(draft).rsplit("/", 1)[-1].removesuffix(".gif")

    def test_pixel_requires_opt_in_and_does_not_expose_mail_identities(
        self,
    ) -> None:
        draft = self.draft(False)
        self.assertIsNone(
            self.tracking.prepare(self.owner, self.account, draft)
        )
        draft = self.draft()
        self.assertIsNone(
            self.tracking.prepare(self.owner, self.account, draft)
        )
        content = self.approve_and_claim(draft)
        url = self.pixel_url(draft)
        self.assertRegex(
            url, r"^https://mail.example.org/email/open/[a-f0-9]{64}\.gif$"
        )
        raw = compose_reply(
            "owner@example.org",
            content,
            "<delivery@example.org>",
            tracking_url=url,
        )
        self.assertIn(b"Content-Type: multipart/alternative", raw)
        self.assertNotIn(
            b"tracking",
            compose_reply(
                "owner@example.org", content, "<delivery@example.org>"
            ),
        )
        for identity in (
            self.owner.user,
            self.owner.tenant,
            self.account,
            draft,
            "recipient",
        ):
            self.assertNotIn(identity, url)

    def test_each_open_has_a_timestamp_and_encrypted_ip_with_live_read_authorization(
        self,
    ) -> None:
        draft = self.draft()
        self.approve_and_claim(draft)
        token = self.pixel_token(draft)
        now = int(time.time())
        self.tracking.record(token, "203.0.113.7", now=now)
        self.tracking.record(token, "2001:db8::2", now=now + 10)
        opens = self.tracking.history(self.owner, self.account, draft)
        events = opens["items"]
        if not isinstance(events, list):
            self.fail("Opening history must contain an event list")
        self.assertEqual(
            [json_at(event, "ip", expected=str) for event in events],
            ["2001:db8::2", "203.0.113.7"],
        )
        self.assertEqual(json_at(opens["items"], 0, "opened_at"), now + 10)
        self.store.grant(self.owner, self.account, self.other.user, ("read",))
        self.assertEqual(
            self.tracking.history(self.other, self.account, draft), opens
        )
        self.store.grant(self.owner, self.account, self.other.user, ())
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            self.tracking.history(self.other, self.account, draft)
        foreign_owner = Principal(tenant="other", user=self.owner.user)
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            self.tracking.history(foreign_owner, self.account, draft)
        with self.store.database() as db:
            payload = "\n".join(db.iterdump(filter="email_%"))
        self.assertIn('INSERT INTO "email_open_events"', payload)
        self.assertIn('INSERT INTO "email_tracking"', payload)
        self.assertNotIn("203.0.113.7", payload)
        self.assertNotIn("2001:db8::2", payload)
        self.assertNotIn(token, payload)

    def test_invalid_and_expired_opens_are_ignored(self) -> None:
        self.tracking.record("unknown", "invalid")
        draft = self.draft()
        self.approve_and_claim(draft)
        token = self.pixel_token(draft)
        self.tracking.record(token, "not-an-ip")
        self.tracking.record(token, "203.0.113.7", now=9_999_999_999)
        self.assertEqual(
            self.tracking.history(self.owner, self.account, draft)["items"],
            [],
        )

    def test_history_rejects_a_malformed_stored_timestamp(self) -> None:
        draft = self.draft()
        self.approve_and_claim(draft)
        token = self.pixel_token(draft)
        self.tracking.record(token, "203.0.113.7")
        with self.store.database() as db:
            db.execute(
                "UPDATE email_open_events SET opened_at=?",
                ("invalid fixture timestamp",),
            )

        with self.assertRaisesRegex(
            MailError, "^Stored tracking record unavailable$"
        ):
            self.tracking.history(self.owner, self.account, draft)

    def test_pixel_replay_rechecks_the_current_send_grant(self) -> None:
        draft = self.draft()
        self.approve_and_claim(draft)
        self.store.grant(self.owner, self.account, self.other.user, ("read",))
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            self.tracking.prepare(self.other, self.account, draft)

        self.store.grant(self.owner, self.account, self.other.user, ("send",))
        pixel = self.tracking.prepare(self.other, self.account, draft)
        self.assertIsNotNone(pixel)
        self.assertEqual(
            self.tracking.prepare(self.owner, self.account, draft), pixel
        )

        self.store.grant(self.owner, self.account, self.other.user, ())
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            self.tracking.prepare(self.other, self.account, draft)

    def test_account_permission_reservation_lasts_until_operation_exits(
        self,
    ) -> None:
        with closing(
            sqlite3.connect(self.store.path, timeout=0, isolation_level=None)
        ) as another:
            with self.store.account_database(
                self.owner, self.account, "send"
            ) as authorized:
                self.assertTrue(authorized.in_transaction)
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    another.execute("BEGIN IMMEDIATE")

            another.execute("BEGIN IMMEDIATE")
            another.rollback()

    def test_concurrent_capture_respects_the_per_draft_event_limit(
        self,
    ) -> None:
        draft = self.draft()
        self.approve_and_claim(draft)
        token = self.pixel_token(draft)
        now = int(time.time())
        self.tracking.record(token, "203.0.113.1", now=now)
        # Seed existing history in one transaction. The contenders use the
        # production capture path independently.
        with self.store.database() as db:
            db.execute("""
                WITH RECURSIVE copies(n) AS (
                    VALUES (1)
                    UNION ALL
                    SELECT n + 1 FROM copies WHERE n < 998
                )
                INSERT INTO email_open_events(token_hash, opened_at, address)
                SELECT sample.token_hash, sample.opened_at, sample.address
                FROM (SELECT token_hash, opened_at, address FROM email_open_events LIMIT 1) sample
                CROSS JOIN copies
            """)

        start = Barrier(2, timeout=5)

        def capture(address: str) -> None:
            _ = start.wait()
            self.tracking.record(token, address, now=now + 1)

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(capture, "203.0.113.2")
            second = workers.submit(capture, "203.0.113.3")
            first.result(timeout=10)
            second.result(timeout=10)

        before = 0
        addresses: list[str] = []
        for _ in range(41):
            page = self.tracking.history(
                self.owner, self.account, draft, before=before
            )
            events = page["items"]
            if not isinstance(events, list):
                self.fail("Opening history must contain an event list")
            addresses.extend(
                json_at(event, "ip", expected=str) for event in events
            )
            before = json_at(page, "next_before", expected=int)
            if before == 0:
                break

        self.assertEqual(before, 0)
        self.assertEqual(len(addresses), 1000)
        self.assertIn(addresses[0], {"203.0.113.2", "203.0.113.3"})
        self.assertEqual(addresses[1:], ["203.0.113.1"] * 999)


if __name__ == "__main__":
    unittest.main()
