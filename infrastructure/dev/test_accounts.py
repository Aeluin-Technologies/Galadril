"""Protects administrator-only references used by local account enrollment."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from infrastructure.dev.galadril_dev import accounts as local_accounts
from infrastructure.dev.galadril_dev.accounts import (
    bind_identity,
    identity_payload,
)


class LocalAccountTest(unittest.TestCase):
    def test_enrollment_requires_operator_key_before_any_identity_access(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"SSO_PROVISIONING_KEY": ""}):
                with patch.object(
                    local_accounts,
                    "request_private_identity",
                    new_callable=AsyncMock,
                ) as request:
                    with self.assertRaisesRegex(
                        ValueError, "SSO_PROVISIONING_KEY"
                    ):
                        asyncio.run(
                            local_accounts.enroll(
                                "test@example.com",
                                "https://localhost:8080",
                                Path(directory) / "ca.pem",
                                Path(directory),
                                True,
                            )
                        )
                    request.assert_not_awaited()

    def test_private_identity_failures_keep_the_http_status(self) -> None:
        process = SimpleNamespace(
            returncode=0,
            communicate=AsyncMock(
                return_value=(b'{"status":404,"body":null}', b"")
            ),
        )
        with patch.object(
            asyncio, "create_subprocess_exec", return_value=process
        ):
            with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
                asyncio.run(
                    local_accounts.request_private_identity(
                        "http://127.0.0.1:4434/admin/identities/missing",
                        None,
                        "GET",
                        compose_command=("docker", "compose"),
                    )
                )

    def test_private_identity_status_rejects_boolean_instead_of_reporting_http_failure(
        self,
    ) -> None:
        process = SimpleNamespace(
            returncode=0,
            communicate=AsyncMock(
                return_value=(b'{"status":true,"body":null}', b"")
            ),
        )
        with patch.object(
            asyncio, "create_subprocess_exec", return_value=process
        ):
            with self.assertRaisesRegex(
                RuntimeError, "Invalid private identity API response"
            ):
                asyncio.run(
                    local_accounts.request_private_identity(
                        "http://127.0.0.1:4434/admin/identities/fixture",
                        None,
                        "GET",
                        compose_command=("docker", "compose"),
                    )
                )

    def test_cancelled_identity_request_terminates_and_reaps_the_command(
        self,
    ) -> None:
        async def verify() -> None:
            started = asyncio.Event()
            blocked = asyncio.Event()
            reaped = asyncio.Event()

            async def communicate(
                payload: bytes | None = None,
            ) -> tuple[bytes, bytes]:
                if payload is None:
                    reaped.set()
                else:
                    started.set()
                    await blocked.wait()
                return b"", b""

            kill = Mock(side_effect=ProcessLookupError)
            process = SimpleNamespace(kill=kill, communicate=communicate)
            with patch.object(
                asyncio, "create_subprocess_exec", return_value=process
            ):
                request = asyncio.create_task(
                    local_accounts.request_private_identity(
                        "http://127.0.0.1:4434/admin/identities/fixture",
                        None,
                        "GET",
                        compose_command=("docker", "compose"),
                    )
                )
                await asyncio.wait_for(started.wait(), timeout=1)
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request

            kill.assert_called_once()
            self.assertTrue(reaped.is_set())

        asyncio.run(verify())

    def test_private_request_uses_managed_compose_and_retries_only_missing_node_binary(
        self,
    ) -> None:
        missing = SimpleNamespace(
            returncode=127,
            communicate=AsyncMock(return_value=(b"", b"not found")),
        )
        success = SimpleNamespace(
            returncode=0,
            communicate=AsyncMock(
                return_value=(b'{"status":200,"body":{}}', b"")
            ),
        )
        with patch.object(
            asyncio, "create_subprocess_exec", side_effect=[missing, success]
        ) as spawn:
            asyncio.run(
                local_accounts.request_private_identity(
                    "http://127.0.0.1:4434/admin/identities",
                    {},
                    "POST",
                    compose_command=(
                        "docker",
                        "compose",
                        "--env-file",
                        "/managed.env",
                    ),
                    environment={"COMPOSE_PROJECT_NAME": "test"},
                )
            )
            self.assertEqual(spawn.call_count, 2)
            first, second = spawn.call_args_list
            self.assertIn("/managed.env", first.args)
            self.assertIn("/nodejs/bin/node", first.args)
            self.assertIn("/usr/local/bin/node", second.args)
            self.assertNotIn("password", str(first.args))

    def test_failed_identity_post_is_not_replayed(self) -> None:
        failed = SimpleNamespace(
            returncode=1,
            communicate=AsyncMock(return_value=(b"", b"request failed")),
        )
        with patch.object(
            asyncio, "create_subprocess_exec", return_value=failed
        ) as spawn:
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    local_accounts.request_private_identity(
                        "http://127.0.0.1:4434/admin/identities",
                        {},
                        "POST",
                        compose_command=("docker", "compose"),
                        environment={},
                    )
                )
            self.assertEqual(spawn.call_count, 1)

    def test_missing_identity_requires_explicit_recreation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "account.json"
            original = '{"identity":"old","request_id":"request"}'
            state.write_text(original)
            with patch.object(
                local_accounts,
                "request_private_identity",
                side_effect=local_accounts.IdentityApiError(404),
            ):
                with self.assertRaisesRegex(ValueError, "--recreate-missing"):
                    asyncio.run(local_accounts.saved_identity(state, False))
                self.assertEqual(state.read_text(), original)
                self.assertIsNone(
                    asyncio.run(local_accounts.saved_identity(state, True))
                )
            self.assertFalse(state.exists())
            self.assertEqual(len(list(Path(directory).glob("*.previous-*"))), 1)

    def test_identity_service_failure_never_discards_enrollment_state(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "account.json"
            original = '{"identity":"old","request_id":"request"}'
            state.write_text(original)
            with patch.object(
                local_accounts,
                "request_private_identity",
                side_effect=local_accounts.IdentityApiError(503),
            ):
                with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                    asyncio.run(local_accounts.saved_identity(state, True))
            self.assertEqual(state.read_text(), original)

    def test_credentials_and_authorization_references_have_separate_owners(
        self,
    ) -> None:
        payload = identity_payload(
            "tester@example.invalid", "a-long-test-password"
        )
        self.assertEqual(payload["traits"], {"email": "tester@example.invalid"})
        bound = bind_identity(
            {
                "traits": payload["traits"],
                "state": "active",
                "schema_id": "local",
            },
            {"organization": "tenant", "owner": "user"},
        )
        self.assertEqual(
            bound["metadata_admin"],
            {"galadril": {"tenant_id": "tenant", "user_id": "user"}},
        )
        self.assertNotIn("credentials", bound)
        with self.assertRaises(ValueError):
            bind_identity({}, {"organization": "../other", "owner": "user"})


if __name__ == "__main__":
    unittest.main()
