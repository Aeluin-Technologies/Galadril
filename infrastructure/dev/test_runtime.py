"""CLI process boundaries must preserve errors without leaking credentials."""

from __future__ import annotations

import asyncio
import json
import ssl
import unittest
from io import StringIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Never
from unittest.mock import AsyncMock, Mock, patch

import httpx
from pydantic import SecretStr
from rich.console import Console

from infrastructure.dev.galadril_dev import cli
from infrastructure.dev.galadril_dev.bootstrap import Bootstrap, State
from infrastructure.dev.galadril_dev.files import BootstrapError
from infrastructure.dev.galadril_dev.runtime import (
    CommandError,
    ContainerStatus,
    pin_compiler_images,
    run,
    trust_command,
    wait_for_compiler,
)


class _RuntimeBootstrap(Bootstrap):
    def __init__(self, environment: dict[str, str] | None = None) -> None:
        super().__init__(Path("/private"))
        self.state = Path("/private/state")
        self.values = {} if environment is None else environment.copy()
        self.updates: list[dict[str, str]] = []

    async def initialize(
        self,
        *,
        import_env: Path | None = None,
        openai_key: SecretStr | None = None,
    ) -> State:
        return State(
            project="test",
            origin="https://test.example",
            openai_configured=True,
        )

    def environment(self) -> dict[str, str]:
        return self.values.copy()

    def update_environment(self, values: dict[str, str]) -> None:
        self.updates.append(values.copy())
        self.values.update(values)

    def compose_arguments(self) -> tuple[str, ...]:
        return ("docker", "compose")


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_cli_output_is_english_even_with_french_locale(self) -> None:
        output = StringIO()
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args(
            ["init", "--no-input"], namespace=cli.Arguments()
        )
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.dict("os.environ", {"LANG": "fr_FR.UTF-8"}),
        ):
            await cli.execute(args, Console(file=output, width=160))
        self.assertIn("Private configuration ready", output.getvalue())
        self.assertIn("Next command: up", output.getvalue())

    async def test_interactive_init_keeps_the_key_private_and_respects_trust_choice(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args([], namespace=cli.Arguments())
        output = StringIO()
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(
                _RuntimeBootstrap, "initialize", wraps=bootstrap.initialize
            ) as initialize,
            patch("sys.stdin.isatty", return_value=True),
            patch.object(cli.Prompt, "ask", return_value="init"),
            patch.object(cli.Confirm, "ask", side_effect=[True, False]),
            patch.object(
                cli.getpass, "getpass", return_value="synthetic-wizard-key"
            ),
            patch.object(cli.runtime, "trust", new_callable=AsyncMock) as trust,
        ):
            await cli.execute(args, Console(file=output))

        initialize.assert_awaited_once_with(
            import_env=None, openai_key=SecretStr("synthetic-wizard-key")
        )
        trust.assert_not_awaited()
        self.assertNotIn("synthetic-wizard-key", output.getvalue())

    async def test_up_prepares_bundle_before_starting_with_selected_pull_policy(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap(
            {"AUTH_PUBLIC_ORIGIN": "https://galadril.test"}
        )
        actions: list[tuple[str, Bootstrap, Console | bool]] = []

        async def prepare(config: Bootstrap, output: Console) -> None:
            actions.append(("prepare", config, output))

        async def start(config: Bootstrap, *, pull: bool) -> None:
            actions.append(("start", config, pull))

        args = cli.parser().parse_args(
            ["up", "--no-pull", "--no-input"], namespace=cli.Arguments()
        )
        console = Console(file=StringIO())
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(cli, "prepare_bundle", new=prepare),
            patch.object(cli.runtime, "start", new=start),
        ):
            await cli.execute(args, console)

        self.assertEqual(
            actions,
            [("prepare", bootstrap, console), ("start", bootstrap, False)],
        )

    async def test_bundle_download_io_failure_preserves_caller_cancellation(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def download(_destination: Path, *, stop: Event) -> Never:
            loop.call_soon_threadsafe(started.set)
            if not stop.wait(timeout=2):
                raise TimeoutError("fixture did not receive cancellation")
            raise OSError("fixture transfer closed")

        with patch.object(cli.tex_bundle, "download", new=download):
            task = asyncio.create_task(
                cli.prepare_bundle(bootstrap, Console(file=StringIO()))
            )
            await asyncio.wait_for(started.wait(), timeout=1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        self.assertEqual(bootstrap.updates, [])

    async def test_trust_installs_the_ca_once_after_initializing(self) -> None:
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args(
            ["trust", "--trust", "--no-input"], namespace=cli.Arguments()
        )
        output = StringIO()
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(cli.runtime, "trust", new_callable=AsyncMock) as trust,
        ):
            await cli.execute(args, Console(file=output))

        trust.assert_awaited_once_with(bootstrap)
        self.assertIn("Local CA installed", output.getvalue())

    async def test_headless_tenant_needs_a_password_file_before_enrollment(
        self,
    ) -> None:
        args = cli.parser().parse_args(
            ["tenant", "--email", "example@test.invalid", "--no-input"],
            namespace=cli.Arguments(),
        )
        with patch.object(
            cli.accounts, "enroll", new_callable=AsyncMock
        ) as enroll:
            with self.assertRaisesRegex(BootstrapError, "--password-file"):
                await cli.execute(args, Console(file=StringIO()))

        enroll.assert_not_awaited()

    async def test_doctor_checks_login_without_following_redirects_or_env_proxies(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap(
            {"AUTH_PUBLIC_ORIGIN": "https://galadril.test"}
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        requests: list[httpx.Request] = []

        def unavailable(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(503)

        client = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
        args = cli.parser().parse_args(
            ["doctor", "--no-input"], namespace=cli.Arguments()
        )
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(cli.runtime, "validate_host", new_callable=AsyncMock),
            patch.object(
                cli.runtime,
                "containers",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch.object(
                cli.runtime, "wait_for_compiler", new_callable=AsyncMock
            ) as ready,
            patch.object(
                ssl, "create_default_context", return_value=context
            ) as default_context,
            patch.object(
                httpx, "AsyncClient", return_value=client
            ) as configured_client,
        ):
            with self.assertRaisesRegex(
                BootstrapError, "HTTPS application is unavailable"
            ):
                await cli.execute(args, Console(file=StringIO()))

        ready.assert_awaited_once_with(bootstrap)
        default_context.assert_called_once_with(
            cafile=str(bootstrap.state / "identity/ca.pem")
        )
        configured_client.assert_called_once_with(
            verify=context, trust_env=False, timeout=10, follow_redirects=False
        )
        self.assertEqual(
            [str(request.url) for request in requests],
            ["https://galadril.test/login"],
        )

    async def test_headless_command_requires_an_action_without_prompting(
        self,
    ) -> None:
        args = cli.parser().parse_args(
            ["--no-input"], namespace=cli.Arguments()
        )
        with patch.object(cli.Prompt, "ask") as ask:
            with self.assertRaisesRegex(BootstrapError, "Choose a command"):
                await cli.execute(args, Console(file=StringIO()))

        ask.assert_not_called()

    async def test_down_stops_the_managed_project_without_removing_volumes(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args(
            ["down", "--no-input"], namespace=cli.Arguments()
        )
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(cli.runtime, "run", new_callable=AsyncMock) as docker,
        ):
            await cli.execute(args, Console(file=StringIO()))

        docker.assert_awaited_once_with(
            ("docker", "compose", "down"), environment={}, root=bootstrap.root
        )

    async def test_certificate_renewal_leaves_local_trust_installation_opt_in(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args(
            ["certificates", "--no-input"], namespace=cli.Arguments()
        )
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(cli, "certificates") as certificates,
            patch.object(cli.runtime, "trust", new_callable=AsyncMock) as trust,
        ):
            await cli.execute(args, Console(file=StringIO()))

        certificates.assert_called_once_with(
            bootstrap.state / "identity", renew=True
        )
        trust.assert_not_awaited()

    async def test_token_command_needs_both_existing_account_references(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args(
            ["token", "--subject", "fixture-account", "--no-input"],
            namespace=cli.Arguments(),
        )
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(_RuntimeBootstrap, "token") as issue,
        ):
            with self.assertRaisesRegex(
                BootstrapError, "--subject and --tenant"
            ):
                await cli.execute(args, Console(file=StringIO()))

        issue.assert_not_called()

    async def test_token_command_passes_existing_subject_and_tenant_to_the_issuer(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        args = cli.parser().parse_args(
            [
                "token",
                "--subject",
                "fixture-account",
                "--tenant",
                "fixture-tenant",
                "--no-input",
            ],
            namespace=cli.Arguments(),
        )
        output = StringIO()
        destination = bootstrap.state / "token.jwt"
        with (
            patch.object(cli, "Bootstrap", return_value=bootstrap),
            patch.object(
                _RuntimeBootstrap, "token", return_value=destination
            ) as issue,
        ):
            await cli.execute(args, Console(file=output))

        issue.assert_called_once_with("fixture-account", "fixture-tenant")
        self.assertIn(str(destination), output.getvalue())

    async def test_readiness_uses_health_rpc_instead_of_otlp_log_output(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        status = ContainerStatus(
            Name="compiler", Service="document-compiler", State="running"
        )
        with (
            patch(
                "infrastructure.dev.galadril_dev.runtime.containers",
                new_callable=AsyncMock,
                return_value=[status],
            ),
            patch(
                "infrastructure.dev.galadril_dev.runtime.run",
                new_callable=AsyncMock,
                return_value="",
            ) as execute,
            patch("asyncio.sleep", new_callable=AsyncMock),
        ):
            await wait_for_compiler(bootstrap)
        self.assertEqual(
            execute.call_args.args[0][-5:],
            (
                "exec",
                "--no-TTY",
                "document-compiler",
                "/document-compiler",
                "--check-ready",
            ),
        )

    async def test_local_content_addressed_images_are_already_immutable(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap(
            {
                "GALADRIL_DOCUMENT_COMPILER_IMAGE": "sha256:" + "a" * 64,
                "GALADRIL_DOCUMENT_WORKER_IMAGE": "sha256:" + "b" * 64,
                "DOCUMENT_COMPILER_BUNDLE_SHA256": "c" * 64,
            }
        )
        with patch(
            "infrastructure.dev.galadril_dev.runtime.run",
            new_callable=AsyncMock,
        ) as execute:
            await pin_compiler_images(bootstrap, pull=False)
        execute.assert_not_awaited()
        (update,) = bootstrap.updates
        revision = update["DOCUMENT_COMPILER_RUNTIME_REVISION"]
        self.assertRegex(revision, r"^[0-9a-f]{64}$")

        await pin_compiler_images(bootstrap, pull=False)
        self.assertEqual(bootstrap.updates, [update])

    async def test_worker_and_bundle_changes_select_separate_public_volumes(
        self,
    ) -> None:
        async def select(worker: str, bundle: str) -> str:
            bootstrap = _RuntimeBootstrap(
                {
                    "GALADRIL_DOCUMENT_COMPILER_IMAGE": "sha256:" + "a" * 64,
                    "GALADRIL_DOCUMENT_WORKER_IMAGE": worker,
                    "DOCUMENT_COMPILER_BUNDLE_SHA256": bundle,
                }
            )
            await pin_compiler_images(bootstrap, pull=False)
            (update,) = bootstrap.updates
            return update["DOCUMENT_COMPILER_RUNTIME_REVISION"]

        original = await select("sha256:" + "b" * 64, "c" * 64)
        self.assertEqual(original, await select("sha256:" + "b" * 64, "c" * 64))
        self.assertEqual(
            original,
            await select("registry.test/worker@sha256:" + "b" * 64, "c" * 64),
        )
        self.assertNotEqual(
            original, await select("sha256:" + "d" * 64, "c" * 64)
        )
        self.assertNotEqual(
            original, await select("sha256:" + "b" * 64, "d" * 64)
        )

    async def test_invalid_runtime_provenance_is_not_published(self) -> None:
        bootstrap = _RuntimeBootstrap(
            {
                "GALADRIL_DOCUMENT_COMPILER_IMAGE": "sha256:" + "a" * 64,
                "GALADRIL_DOCUMENT_WORKER_IMAGE": "registry.test/worker@sha256:invalid",
                "DOCUMENT_COMPILER_BUNDLE_SHA256": "c" * 64,
            }
        )

        with self.assertRaises(BootstrapError):
            await pin_compiler_images(bootstrap, pull=False)
        self.assertEqual(bootstrap.updates, [])

    async def test_malformed_compiler_pin_fails_before_invoking_docker(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap(
            {
                "GALADRIL_DOCUMENT_COMPILER_IMAGE": "registry.test/compiler@sha256:invalid",
                "GALADRIL_DOCUMENT_WORKER_IMAGE": "sha256:" + "b" * 64,
                "DOCUMENT_COMPILER_BUNDLE_SHA256": "c" * 64,
            }
        )
        with patch(
            "infrastructure.dev.galadril_dev.runtime.run",
            new_callable=AsyncMock,
        ) as docker:
            with self.assertRaisesRegex(
                BootstrapError, "valid SHA-256 image digest"
            ):
                await pin_compiler_images(bootstrap, pull=False)

        docker.assert_not_awaited()
        self.assertEqual(bootstrap.updates, [])

    async def test_only_valid_digest_from_requested_repository_is_published(
        self,
    ) -> None:
        repository = "registry.test:5443/team/compiler"
        expected = repository + "@sha256:" + "a" * 64
        bootstrap = _RuntimeBootstrap(
            {
                "GALADRIL_DOCUMENT_COMPILER_IMAGE": repository,
                "GALADRIL_DOCUMENT_WORKER_IMAGE": "sha256:" + "b" * 64,
                "DOCUMENT_COMPILER_BUNDLE_SHA256": "c" * 64,
            }
        )
        digests = [
            repository + "@sha256:invalid",
            "registry.test/other@sha256:" + "d" * 64,
            expected,
        ]
        with patch(
            "infrastructure.dev.galadril_dev.runtime.run",
            new_callable=AsyncMock,
            return_value=json.dumps(digests),
        ) as docker:
            await pin_compiler_images(bootstrap, pull=False)

        docker.assert_awaited_once()
        (update,) = bootstrap.updates
        self.assertEqual(update["GALADRIL_DOCUMENT_COMPILER_IMAGE"], expected)

    async def test_subprocess_errors_redact_secrets_and_keep_exit_status(
        self,
    ) -> None:
        process = SimpleNamespace(
            returncode=17,
            communicate=AsyncMock(
                return_value=(
                    b"",
                    b"synthetic-api-secret-inherited-suffix / synthetic-api-secret was denied",
                )
            ),
        )
        with (
            patch.dict(
                "os.environ",
                {"DEV_TEST_API_TOKEN": "synthetic-api-secret-inherited-suffix"},
            ),
            patch.object(
                asyncio, "create_subprocess_exec", return_value=process
            ) as spawn,
        ):
            with self.assertRaises(CommandError) as failure:
                await run(
                    ("docker", "info"),
                    environment={
                        "SCRIBE_OPENAI_API_KEY": "synthetic-api-secret"
                    },
                )
            self.assertIn(
                "[redacted] / [redacted] was denied", str(failure.exception)
            )
            self.assertNotIn("inherited-suffix", str(failure.exception))
            self.assertEqual(failure.exception.status, 17)
            self.assertEqual(spawn.call_args.args, ("docker", "info"))
            self.assertNotIn("shell", spawn.call_args.kwargs)

    async def test_timeout_kills_and_reaps_command(self) -> None:
        kill = Mock()
        communicate = AsyncMock(side_effect=[TimeoutError(), (b"", b"")])
        process = SimpleNamespace(kill=kill, communicate=communicate)
        with patch.object(
            asyncio, "create_subprocess_exec", return_value=process
        ):
            with self.assertRaises(CommandError):
                await run(("docker", "info"), environment={}, timeout=0.01)
        kill.assert_called_once()
        self.assertEqual(communicate.await_count, 2)

    async def test_cancelled_command_reaps_a_process_that_has_already_exited(
        self,
    ) -> None:
        started = asyncio.Event()
        stopped = asyncio.Event()
        reaped = asyncio.Event()

        async def communicate() -> tuple[bytes, bytes]:
            if started.is_set():
                reaped.set()
            else:
                started.set()
                await stopped.wait()
            return b"", b""

        kill = Mock(side_effect=ProcessLookupError)
        process = SimpleNamespace(kill=kill, communicate=communicate)
        with patch.object(
            asyncio, "create_subprocess_exec", return_value=process
        ):
            command = asyncio.create_task(
                run(("docker", "info"), environment={})
            )
            await asyncio.wait_for(started.wait(), timeout=1)
            command.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await command

        kill.assert_called_once()
        self.assertTrue(reaped.is_set())

    async def test_linux_trust_installs_only_the_public_ca_and_refreshes_the_store(
        self,
    ) -> None:
        bootstrap = _RuntimeBootstrap()
        commands: list[tuple[str, ...]] = []

        async def spawn(*command: str) -> SimpleNamespace:
            commands.append(command)
            return SimpleNamespace(wait=AsyncMock(return_value=0))

        with (
            patch("platform.system", return_value="Linux"),
            patch(
                "shutil.which", return_value="/usr/sbin/update-ca-certificates"
            ),
            patch.object(asyncio, "create_subprocess_exec", new=spawn),
        ):
            await cli.runtime.trust(bootstrap)

        self.assertEqual(
            commands,
            [
                (
                    "sudo",
                    "install",
                    "-m",
                    "0644",
                    str(bootstrap.state / "identity/ca.pem"),
                    "/usr/local/share/ca-certificates/galadril-development.crt",
                ),
                ("sudo", "update-ca-certificates"),
            ],
        )

    async def test_macos_trust_refusal_is_reported(self) -> None:
        bootstrap = _RuntimeBootstrap()
        process = SimpleNamespace(wait=AsyncMock(return_value=1))
        with (
            patch("platform.system", return_value="Darwin"),
            patch.object(
                asyncio, "create_subprocess_exec", return_value=process
            ),
        ):
            with self.assertRaisesRegex(
                BootstrapError, "trust installation was declined"
            ):
                await cli.runtime.trust(bootstrap)

    def test_trust_is_explicit_user_scoped_on_macos(self) -> None:
        command = trust_command("Darwin", "/trusted/ca.pem", "/home/test")
        self.assertEqual(command[0], "security")
        self.assertIn("/home/test/Library/Keychains/login.keychain-db", command)
        self.assertNotIn("-d", command)
        self.assertNotIn("/Library/Keychains/System.keychain", command)
        self.assertNotIn("--insecure", command)


if __name__ == "__main__":
    unittest.main()
