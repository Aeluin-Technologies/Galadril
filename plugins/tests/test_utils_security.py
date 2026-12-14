"""Regressions for independently authorized encrypted email connections."""

import tempfile
import unittest
from pathlib import Path

from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    MailIngestionSource,
    Principal,
)
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import JsonValue, SecretStr, TypeAdapter

from plugins.tests.json_assertions import json_at


def _entries_at(
    result: dict[str, JsonValue], key: str = "items"
) -> list[JsonValue]:
    """Require a JSON array before inspecting a page or thread's entries."""

    entries = result[key]
    if not isinstance(entries, list):
        raise AssertionError(f"Expected a JSON array in {key!r}")
    return entries


class ConnectionSecurity(unittest.TestCase):
    def test_search_includes_recipients_and_filenames_within_grant(
        self,
    ) -> None:
        from email.message import EmailMessage

        from galadril_plugins.utils.connectors.mime import parse_message

        envelope = EmailMessage()
        envelope["From"] = "sender@example.org"
        envelope["To"] = "operations@example.org"
        envelope["Cc"] = "supervision@example.org"
        envelope.set_content("See file")
        envelope.add_attachment(
            b"confidential-byte-string",
            maintype="application",
            subtype="octet-stream",
            filename="stocktake.csv",
        )
        self.store.record_message(
            self.owner,
            self.account_id,
            "Sent",
            1,
            1,
            parse_message(envelope.as_bytes()),
        )
        for word in ("operations", "supervision", "stocktake"):
            matches = self.store.messages(
                self.owner, self.account_id, query=word
            )
            self.assertEqual(len(matches), 1)
            with self.assertRaises(MailError):
                self.store.messages(self.editor, self.account_id, query=word)
        self.assertFalse(
            self.store.messages(
                self.owner, self.account_id, query="confidential"
            )
        )

    def test_malformed_persisted_grants_fail_closed(self) -> None:
        identifier = self.account_id
        self.store.grant(self.owner, identifier, self.editor.user, ("edit",))
        self.store.require_account_right(self.editor, identifier, "edit")
        self.store.connection(self.editor, identifier, "edit")

        with self.store.database() as db:
            db.execute(
                "UPDATE grants SET rights=? WHERE tenant=? AND account=? AND user=?",
                ('"edit"', self.owner.tenant, identifier, self.editor.user),
            )

        for check in (self.store.require_account_right, self.store.connection):
            with self.assertRaisesRegex(MailError, "FORBIDDEN"):
                _ = check(self.editor, identifier, "edit")

    def test_default_signature_contains_no_visible_reference(self) -> None:
        from galadril_plugins.utils.models import ResponseProfile

        self.assertEqual(ResponseProfile(model="local").signature, "")

    def test_message_and_thread_ids_remain_searchable_without_visible_references(
        self,
    ) -> None:
        from galadril_plugins.utils.connectors.mime import parse_message

        root = parse_message(
            b"From: sender@example.org\r\nTo: owner@example.org\r\nMessage-ID: <root-independent@example.org>\r\nSubject: Original\r\n\r\nNo visible reference"
        )
        reply = parse_message(
            b"From: sender@example.org\r\nTo: owner@example.org\r\nMessage-ID: <reply-independent@example.org>\r\nReferences: <root-independent@example.org>\r\nIn-Reply-To: <root-independent@example.org>\r\nSubject: Different title\r\n\r\nNo visible reference"
        )
        self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 301, root
        )
        reply_id = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 302, reply
        )
        matches = _entries_at(
            self.store.message_page(
                self.owner, self.account_id, query=reply.message_id
            )
        )
        self.assertEqual(
            [json_at(item, "id", expected=str) for item in matches], [reply_id]
        )
        thread_matches = _entries_at(
            self.store.message_page(
                self.owner, self.account_id, query=root.thread_id
            )
        )
        self.assertEqual(len(thread_matches), 2)

        thread = self.store.thread(self.owner, self.account_id, reply_id)
        self.assertEqual(thread["thread_id"], root.message_id)
        self.assertEqual(len(_entries_at(thread, "messages")), 2)

    def test_proposal_delivery_status_survives_reload_without_revealing_the_sender(
        self,
    ) -> None:
        from galadril_plugins.utils.models import DraftInput

        draft_id = "a" * 32
        self.assertEqual(
            self.store.proposal_status(self.owner, draft_id), {"status": "new"}
        )
        draft = self.store.save_draft(
            self.owner,
            self.account_id,
            draft_id,
            None,
            DraftInput(
                to=("recipient@example.org",), subject="Hello", body="Review"
            ),
        )
        revision = json_at(draft, "revision", expected=int)
        self.store.approve(self.owner, self.account_id, draft_id, revision)
        self.store.claim_send(self.owner, self.account_id, draft_id, revision)
        self.store.finish_send(self.owner, self.account_id, draft_id, True)
        result = self.store.proposal_status(self.owner, draft_id)
        self.assertEqual(result, {"status": "sent"})
        with self.assertRaises(MailError):
            self.store.proposal_status(
                Principal(tenant=self.owner.tenant, user="other"), draft_id
            )

    def test_mail_search_ignores_accents_and_matches_words_in_any_order(
        self,
    ) -> None:
        from galadril_plugins.utils.connectors.mime import parse_message

        message = parse_message(
            "From: sender@example.org\r\nTo: support@example.org\r\nMessage-ID: <search@example.org>\r\nSubject: Changement de contenu de Mathématiques L3\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nProgramme modifié".encode()
        )
        self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 1, message
        )
        for query in (
            "mathematiques",
            "L3 MATHEMATIQUES",
            "  programme   modifie  ",
            "mathematiqes changment",
            "mathématiqeus",
            "contennu",
        ):
            matches = _entries_at(
                self.store.message_page(
                    self.owner, self.account_id, query=query
                )
            )
            self.assertEqual(len(matches), 1)

        self.assertEqual(
            _entries_at(
                self.store.message_page(
                    self.owner, self.account_id, query="unknown"
                )
            ),
            [],
        )
        self.assertEqual(
            _entries_at(
                self.store.message_page(self.owner, self.account_id, query="L4")
            ),
            [],
        )

    def test_thread_references_follow_message_ids_and_survive_redelivery(
        self,
    ) -> None:
        from galadril_plugins.utils.connectors.mime import parse_message
        from galadril_plugins.utils.models import DraftInput

        root = parse_message(
            b"From: sender@example.org\r\nTo: support@example.org\r\nMessage-ID: <root@example.org>\r\nSubject: Help\r\n\r\nQuestion"
        )
        root_id = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 101, root
        )
        first = self.store.message(self.owner, self.account_id, root_id)
        self.assertEqual(first.thread_reference, "<root@example.org>/1")
        reply = parse_message(
            b"From: sender@example.org\r\nTo: support@example.org\r\nMessage-ID: <reply@example.org>\r\nReferences: <root@example.org>\r\nIn-Reply-To: <root@example.org>\r\nSubject: Re: Help\r\n\r\nMore"
        )
        reply_id = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 102, reply
        )
        self.store.record_message(
            self.owner, self.account_id, "Archive", 1, 10, reply
        )
        second = self.store.message(self.owner, self.account_id, reply_id)
        self.assertEqual(second.thread_reference, "<root@example.org>/2")
        outgoing = self.store.save_draft(
            self.owner,
            self.account_id,
            None,
            None,
            DraftInput(
                to=("sender@example.org",),
                subject="Reply",
                body="Reply",
                reply_to_message_id=reply.message_id,
                references=reply.references,
            ),
            source_reference=second.reference,
        )
        self.assertEqual(
            json_at(outgoing["content"], "thread_reference"),
            "<root@example.org>/3",
        )
        self.store.mark_ingested(
            self.owner,
            self.account_id,
            root_id,
            source_key="tenant-a/raw/email/source.json",
        )
        graph = self.store.thread(self.owner, self.account_id, root_id)
        messages = _entries_at(graph, "messages")
        self.assertEqual(
            json_at(messages[0], "source_key"),
            "tenant-a/raw/email/source.json",
        )
        self.assertEqual(
            [json_at(item, "number") for item in messages], [1, 2, 3]
        )
        self.assertNotIn("private-password", str(graph))
        self.assertNotIn("private-login", str(graph))
        with self.assertRaises(MailError):
            self.store.thread(self.outsider, self.account_id, root_id)

    def test_finalized_source_cannot_cross_mailboxes_or_replace_an_occurrence(
        self,
    ) -> None:
        from galadril_plugins.utils.connectors.mime import parse_message

        alternate = json_at(
            self.store.create(
                self.owner,
                self.value.model_copy(update={"address": "other@example.org"}),
                self.secrets,
            ),
            "id",
            expected=str,
        )
        message = parse_message(
            b"From: sender@example.org\r\nTo: addresses@example.org\r\n"
            b"Message-ID: <same-id@example.org>\r\nSubject: Help\r\n\r\nQuestion"
        )
        captured = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 21, message
        )
        other = self.store.record_message(
            self.owner, alternate, "INBOX", 1, 21, message
        )

        def finalized(nonce: str) -> MailIngestionSource:
            return MailIngestionSource(
                tenant_id=self.owner.tenant,
                account_id=self.account_id,
                occurrence_id=captured,
                key=f"opaque-storage-reference:{nonce}",
                sha256="d" * 64,
            )

        first = finalized("a" * 32)
        self.store.mark_ingested(
            self.owner, self.account_id, captured, finalized_source=first
        )
        self.store.mark_ingested(
            self.owner,
            self.account_id,
            captured,
            finalized_source=finalized("b" * 32),
        )
        with self.assertRaisesRegex(MailError, "does not match the occurrence"):
            self.store.mark_ingested(
                self.owner, alternate, other, finalized_source=first
            )

        (primary,) = _entries_at(
            self.store.thread(self.owner, self.account_id, captured), "messages"
        )
        (secondary,) = _entries_at(
            self.store.thread(self.owner, alternate, other), "messages"
        )
        self.assertEqual(json_at(primary, "source_key"), first.key)
        self.assertEqual(json_at(primary, "received_id"), captured)
        self.assertEqual(json_at(secondary, "received_id"), other)
        self.assertEqual(json_at(secondary, "source_key"), "")
        self.assertFalse(json_at(secondary, "ingested", expected=bool))

    def test_legacy_shared_source_is_hidden_once_its_occurrence_is_ambiguous(
        self,
    ) -> None:
        from galadril_plugins.utils.connectors.mime import parse_message

        message = parse_message(
            b"From: sender@example.org\r\nTo: owner@example.org\r\n"
            b"Message-ID: <legacy@example.org>\r\nSubject: Legacy\r\n\r\nBody"
        )
        first = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 1, message
        )
        legacy_key = "tenant-a/raw/email/legacy.json"
        self.store.mark_ingested(
            self.owner, self.account_id, first, source_key=legacy_key
        )
        (unique,) = _entries_at(
            self.store.thread(self.owner, self.account_id, first), "messages"
        )
        self.assertEqual(json_at(unique, "source_key"), legacy_key)

        self.store.record_message(
            self.owner, self.account_id, "Archive", 2, 1, message
        )
        (shared,) = _entries_at(
            self.store.thread(self.owner, self.account_id, first), "messages"
        )
        self.assertEqual(json_at(shared, "received_id"), first)
        self.assertEqual(json_at(shared, "source_key"), "")

    def test_draft_pages_are_bounded_and_keep_the_account_boundary(
        self,
    ) -> None:
        from galadril_plugins.utils.models import DraftInput

        for number in range(26):
            self.store.save_draft(
                self.owner,
                self.account_id,
                None,
                None,
                DraftInput(
                    to=("to@example.org",),
                    subject=f"Draft {number}",
                    body="Body",
                ),
            )
        first = self.store.draft_page(self.owner, self.account_id)
        first_items = _entries_at(first)
        self.assertEqual(len(first_items), 25)
        next_before = json_at(first, "next_before", expected=int)
        self.assertGreater(next_before, 0)

        second = self.store.draft_page(
            self.owner, self.account_id, before=next_before
        )
        second_items = _entries_at(second)
        self.assertEqual(len(second_items), 1)
        self.assertEqual(second["next_before"], 0)
        self.assertFalse(
            {json_at(item, "id", expected=str) for item in first_items}
            & {json_at(item, "id", expected=str) for item in second_items}
        )
        with self.assertRaises(MailError):
            self.store.draft_page(self.outsider, self.account_id)

    def test_receiving_our_own_sent_message_keeps_its_verified_reference(
        self,
    ) -> None:
        from galadril_plugins.utils.connectors.mime import (
            compose_reply,
            parse_message,
        )
        from galadril_plugins.utils.models import DraftInput

        config, _ = self.store.connection(self.owner, self.account_id, "use")
        draft = self.store.save_draft(
            self.owner,
            self.account_id,
            None,
            None,
            DraftInput(to=(config.address,), subject="Test", body="Test"),
        )
        draft_id = json_at(draft, "id", expected=str)
        revision = json_at(draft, "revision", expected=int)
        self.store.approve(self.owner, self.account_id, draft_id, revision)
        content = self.store.claim_send(
            self.owner, self.account_id, draft_id, revision
        )
        self.store.finish_send(self.owner, self.account_id, draft_id, True)
        message = parse_message(
            compose_reply(
                config.address,
                content,
                json_at(draft, "delivery_id", expected=str),
            )
        )
        key = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 42, message
        )
        received = self.store.message(self.owner, self.account_id, key)
        self.assertEqual(received.reference, content.reference)
        forged = message.model_copy(
            update={"message_id": "<unrecognized@example.org>"}
        )
        other = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 43, forged
        )
        self.assertNotEqual(
            self.store.message(self.owner, self.account_id, other).reference,
            content.reference,
        )

    def test_reference_survives_collection_replay_and_reply_edits(self) -> None:
        from galadril_plugins.utils.connectors.mime import parse_message
        from galadril_plugins.utils.models import DraftInput

        message = parse_message(
            b"From: sender@example.org\r\nTo: support@example.org\r\nMessage-ID: <reference@example.org>\r\nSubject: Help\r\n\r\nQuestion"
        )
        key = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 1, message
        )
        repeated = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 1, message
        )
        self.assertEqual(key, repeated)
        collected = self.store.message(self.owner, self.account_id, key)
        self.assertEqual(collected.reference, "GDR-" + key.upper())
        matches = _entries_at(
            self.store.message_page(
                self.owner, self.account_id, query=collected.reference
            )
        )
        self.assertEqual(len(matches), 1)
        draft = self.store.save_draft(
            self.owner,
            self.account_id,
            None,
            None,
            DraftInput(
                to=("sender@example.org",), subject="Reply", body="Reply"
            ),
            source_reference=collected.reference,
        )
        self.assertEqual(
            json_at(draft["content"], "reference"), collected.reference
        )
        edited = self.store.save_draft(
            self.owner,
            self.account_id,
            json_at(draft, "id", expected=str),
            json_at(draft, "revision", expected=int),
            DraftInput(
                to=("sender@example.org",),
                subject="Edited",
                body="Edited",
                reference="GDR-" + "F" * 32,
            ),
        )
        self.assertEqual(
            json_at(edited["content"], "reference"), collected.reference
        )

    def test_one_proposal_cannot_be_resent_through_another_account(
        self,
    ) -> None:
        from galadril_plugins.utils.models import DraftInput

        second = self.store.create(
            self.owner,
            self.value.model_copy(update={"address": "other@example.org"}),
            Credentials(username="other", password=SecretStr("private")),
        )
        draft = DraftInput(
            to=("recipient@example.org",), subject="Test", body="Test"
        )
        identifier = "d" * 32
        self.store.save_draft(
            self.owner, self.account_id, identifier, None, draft
        )
        with self.assertRaisesRegex(MailError, "CONFLICT"):
            self.store.save_draft(
                self.owner,
                json_at(second, "id", expected=str),
                identifier,
                None,
                draft,
            )

    def test_password_only_rotation_preserves_private_login_and_blocks_redirection(
        self,
    ) -> None:
        from galadril_plugins.utils.models import PasswordReplacement

        self.store.grant(self.owner, self.account_id, "editor", ("edit",))
        config, original = self.store.connection(
            self.owner, self.account_id, "use"
        )
        updated = self.store.update(
            self.editor,
            self.account_id,
            1,
            config,
            PasswordReplacement(password=SecretStr("replacement")),
        )
        current = self.store.reveal(self.owner, self.account_id)
        self.assertEqual(current.username, original.username)
        self.assertEqual(current.password.get_secret_value(), "replacement")
        with self.assertRaises(MailError):
            self.store.reveal(self.editor, self.account_id)
        with self.assertRaises(MailError):
            self.store.update(
                self.editor,
                self.account_id,
                json_at(updated, "revision", expected=int),
                config.model_copy(update={"imap_host": "attacker.example.org"}),
                PasswordReplacement(password=SecretStr("new-secret")),
            )

    def test_credentials_cannot_inject_protocol_commands(self) -> None:
        with self.assertRaises(ValueError):
            Credentials(
                username="login",
                password=SecretStr("password\r\nUID MOVE 1 INBOX"),
            )

    def test_modification_right_exposes_only_editable_metadata(self) -> None:
        self.store.grant(self.owner, self.account_id, "editor", ("edit",))
        visible = self.store.accounts(self.editor)
        self.assertEqual(len(visible), 1)
        self.assertNotIn("private-password", str(visible))
        self.assertFalse(visible[0]["can_manage_access"])
        self.assertTrue(self.store.accounts(self.owner)[0]["can_manage_access"])
        with self.assertRaises(MailError):
            self.store.reveal(self.editor, self.account_id)

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "mail.db"
        self.store = MailStore(self.path, {"v1": bytes(range(32))}, "v1")
        self.owner = Principal(tenant="tenant-a", user="owner")
        self.editor = Principal(tenant="tenant-a", user="editor")
        self.outsider = Principal(tenant="tenant-b", user="owner")
        self.value = ConnectionInput(
            name="Support",
            address="support@example.org",
            imap_host="imap.example.org",
            smtp_host="smtp.example.org",
        )
        self.secrets = Credentials(
            username="private-login", password=SecretStr("private-password")
        )
        account = self.store.create(self.owner, self.value, self.secrets)
        self.account_id = json_at(account, "id", expected=str)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_pipeline_access_does_not_grant_connection_or_secret_access(
        self,
    ) -> None:
        self.assertEqual(self.store.accounts(self.editor), [])
        for actor in (self.editor, self.outsider):
            with self.assertRaises(MailError):
                self.store.reveal(actor, self.account_id)
            with self.assertRaises(MailError):
                self.store.update(actor, self.account_id, 1, self.value, None)

    def test_revoked_mail_reader_keeps_account_metadata_only(self) -> None:
        """Check each mail read against the persisted grant after revocation."""
        from galadril_plugins.utils.connectors.mime import parse_message

        message = parse_message(
            b"From: sender@example.org\r\nTo: support@example.org\r\nMessage-ID: <retained@example.org>\r\n\r\nPrivate fixture"
        )
        message_id = self.store.record_message(
            self.owner, self.account_id, "INBOX", 1, 1, message
        )
        self.store.grant(
            self.owner, self.account_id, self.editor.user, ("view", "read")
        )
        self.assertEqual(
            self.store.message(self.editor, self.account_id, message_id).body,
            message.body,
        )
        self.assertEqual(
            len(
                _entries_at(
                    self.store.thread(self.editor, self.account_id, message_id),
                    "messages",
                )
            ),
            1,
        )

        self.store.grant(
            self.owner, self.account_id, self.editor.user, ("view",)
        )
        reopened = MailStore(self.path, {"v1": bytes(range(32))}, "v1")
        (public,) = reopened.accounts(self.editor)
        self.assertEqual(json_at(public, "id", expected=str), self.account_id)
        self.assertEqual(public["rights"], ["view"])

        for read in (reopened.message, reopened.thread):
            with (
                self.subTest(read=read.__name__),
                self.assertRaisesRegex(MailError, "^FORBIDDEN$"),
            ):
                _ = read(self.editor, self.account_id, message_id)
        with self.assertRaisesRegex(MailError, "^FORBIDDEN$"):
            reopened.message_page(self.editor, self.account_id)
        self.assertEqual(
            reopened.message(self.owner, self.account_id, message_id).body,
            message.body,
        )

    def test_editor_rotates_without_reading_old_credentials(self) -> None:
        identifier = self.account_id
        self.store.grant(
            self.owner, identifier, "editor", ("view", "edit", "delete")
        )
        public = self.store.accounts(self.editor)
        self.assertNotIn("private-login", str(public))
        self.assertNotIn("private-password", str(public))
        with self.assertRaises(MailError):
            self.store.reveal(self.editor, identifier)
        self.store.update(
            self.editor,
            identifier,
            1,
            self.value,
            Credentials(
                username="new-login", password=SecretStr("new-password")
            ),
        )
        self.assertEqual(
            self.store.reveal(
                self.owner, identifier
            ).password.get_secret_value(),
            "new-password",
        )
        self.store.delete(self.editor, identifier, 2)
        self.assertEqual(self.store.accounts(self.owner), [])

    def test_secrets_and_mail_are_encrypted_on_disk_and_bound_to_account(
        self,
    ) -> None:
        disk = self.path.read_bytes()
        self.assertNotIn(b"private-login", disk)
        self.assertNotIn(b"private-password", disk)
        with self.store.database() as db:
            cursor = db.cursor()
            cursor.row_factory = None
            cursor.execute("SELECT secrets FROM accounts")
            (ciphertext,) = TypeAdapter(tuple[str]).validate_python(
                cursor.fetchone(), strict=True
            )

        with self.assertRaises(MailError):
            self.store.decrypt(
                "tenant-b", self.account_id, "credentials", ciphertext
            )
        reopened = MailStore(self.path, {"v1": bytes(range(32))}, "v1")
        self.assertEqual(
            reopened.reveal(self.owner, self.account_id).username,
            "private-login",
        )

    def test_revision_conflicts_and_grant_escalation_fail_closed(self) -> None:
        identifier = self.account_id
        self.store.grant(self.owner, identifier, "editor", ("edit",))
        with self.assertRaises(MailError):
            self.store.grant(self.editor, identifier, "editor", ("reveal",))
        with self.assertRaises(MailError):
            self.store.update(self.owner, identifier, 99, self.value, None)
        self.assertEqual(
            self.store.reveal(self.owner, identifier).username, "private-login"
        )

    def test_editor_cannot_redirect_saved_credentials_to_another_server(
        self,
    ) -> None:
        identifier = self.account_id
        self.store.grant(self.owner, identifier, "editor", ("edit",))
        with self.assertRaises(MailError):
            self.store.update(
                self.editor,
                identifier,
                1,
                self.value.model_copy(
                    update={"smtp_host": "attacker.example.org"}
                ),
                None,
            )


if __name__ == "__main__":
    unittest.main()
