"""One explicit operator interface replaces hand-maintained local scripts and state."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import ssl
import sys
from enum import StrEnum
from pathlib import Path
from threading import Event

import httpx
from pydantic import SecretStr, ValidationError
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from . import accounts, mcp_credentials, runtime, tex_bundle
from .bootstrap import Bootstrap
from .files import BootstrapError, read
from .identity import certificates
from .telemetry import operation


class Action(StrEnum):
    """The operator commands accepted by the CLI and interactive menu."""

    INIT = "init"
    UP = "up"
    DOWN = "down"
    STATUS = "status"
    DOCTOR = "doctor"
    CERTIFICATES = "certificates"
    TRUST = "trust"
    BUNDLE = "bundle"
    TENANT = "tenant"
    TOKEN = "token"
    MCP_KEYS = "mcp-keys"


class Arguments(argparse.Namespace):
    root: Path
    action: str | None
    no_input: bool
    import_env: Path | None
    openai_key_file: Path | None
    trust_ca: bool
    no_pull: bool
    email: str | None
    recreate_missing: bool
    password_file: Path | None
    subject: str | None
    tenant: str | None


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument(
        "action",
        nargs="?",
        choices=tuple(Action),
    )
    result.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[3]
    )
    result.add_argument("--no-input", action="store_true")
    result.add_argument("--import-env", type=Path)
    result.add_argument("--openai-key-file", type=Path)
    result.add_argument(
        "--trust",
        dest="trust_ca",
        action="store_true",
        help="Explicitly install the generated public CA into the OS trust store",
    )
    result.add_argument(
        "--no-pull",
        action="store_true",
        help="Explicitly reuse locally available images",
    )
    result.add_argument(
        "--email",
        help="Create/reuse an isolated test tenant and its administrator",
    )
    result.add_argument("--recreate-missing", action="store_true")
    result.add_argument(
        "--password-file",
        type=Path,
        help="Optional owner-only test password file; never passed in command arguments",
    )
    result.add_argument("--subject")
    result.add_argument("--tenant")
    return result


def private_value(path: Path) -> SecretStr:
    if path.stat().st_mode & 0o077:
        raise BootstrapError(
            "Credential input files must be owner-only (chmod 600)"
        )
    return SecretStr(read(path).decode().strip())


async def prepare_bundle(bootstrap: Bootstrap, console: Console) -> None:
    """Publish bundle provenance after verification and await cleanup on cancellation."""
    destination = bootstrap.state / "document-compiler/bundle"
    console.print(
        "Preparing the complete Tectonic bundle (verified public resources retained for offline use)."
    )
    cancelled = Event()
    worker = asyncio.create_task(
        asyncio.to_thread(tex_bundle.download, destination, stop=cancelled)
    )
    try:
        result = await asyncio.shield(worker)
    except asyncio.CancelledError:
        cancelled.set()
        try:
            await worker
        except (tex_bundle.BundleError, OSError):
            pass
        raise
    await asyncio.to_thread(
        bootstrap.update_environment,
        {"DOCUMENT_COMPILER_BUNDLE_SHA256": result.sha256},
    )
    console.print(f"Bundle ready: {result.files} resources.")


async def _choose_action(
    arguments: Arguments, console: Console, key: SecretStr | None
) -> tuple[Action, SecretStr | None]:
    if arguments.no_input or not sys.stdin.isatty():
        raise BootstrapError("Choose a command, for example: init --no-input")

    console.print(
        Panel(
            "Galadril · local environment\nGenerated configuration, verified certificates and an isolated Tectonic compiler."
        )
    )
    choices = (
        Action.UP,
        Action.INIT,
        Action.DOCTOR,
        Action.TENANT,
        Action.DOWN,
        Action.MCP_KEYS,
    )
    action = Action(
        Prompt.ask(
            "Action",
            choices=[choice.value for choice in choices],
            default=Action.UP.value,
            console=console,
        )
    )
    if action in {Action.UP, Action.INIT}:
        if Confirm.ask(
            "Configure a personal OpenAI key?", default=False, console=console
        ):
            entered = await asyncio.to_thread(
                getpass.getpass, "OpenAI key (hidden): "
            )
            key = SecretStr(entered) if entered else None
        arguments.trust_ca = Confirm.ask(
            "Install the local CA in your trust store?",
            default=True,
            console=console,
        )
    return action, key


async def _inspect_services(
    bootstrap: Bootstrap, console: Console, *, check_login: bool
) -> None:
    await runtime.validate_host(bootstrap)
    items = await runtime.containers(bootstrap)
    table = Table("Service", "State", "Health")
    for item in items:
        table.add_row(item.service, item.state, item.health or "—")
    console.print(table)
    if not check_login:
        return

    await runtime.wait_for_compiler(bootstrap)
    context = ssl.create_default_context(
        cafile=str(bootstrap.state / "identity/ca.pem")
    )
    async with httpx.AsyncClient(
        verify=context, trust_env=False, timeout=10, follow_redirects=False
    ) as client:
        response = await client.get(
            bootstrap.environment()["AUTH_PUBLIC_ORIGIN"] + "/login"
        )
        if response.status_code >= 500:
            raise BootstrapError("The HTTPS application is unavailable")
    console.print("TLS verified; mandatory compiler checks are ready.")


async def _enroll_tenant(
    arguments: Arguments, bootstrap: Bootstrap, console: Console
) -> None:
    email = arguments.email
    if email is None and not arguments.no_input:
        email = Prompt.ask("Test administrator email address", console=console)
    if email is None:
        raise BootstrapError("tenant requires --email")
    if arguments.no_input and arguments.password_file is None:
        raise BootstrapError(
            "Non-interactive account creation requires --password-file"
        )

    environment = bootstrap.environment()
    result = await accounts.enroll(
        email,
        environment["AUTH_PUBLIC_ORIGIN"],
        bootstrap.state / "identity/ca.pem",
        bootstrap.state / "accounts",
        arguments.recreate_missing,
        compose_command=bootstrap.compose_arguments(),
        environment=environment,
        root=bootstrap.root,
        password=private_value(arguments.password_file)
        if arguments.password_file
        else None,
    )
    token = bootstrap.token(result.owner, result.organization)
    console.print(
        f"Tenant: {result.organization}\nAdministrator: {result.email}\nSign in: {result.login}\nTest JWT: {token}",
        markup=False,
    )


async def execute(arguments: Arguments, console: Console) -> None:
    """Run one validated operator command with its required local prerequisites."""
    bootstrap = Bootstrap(arguments.root)
    key = (
        private_value(arguments.openai_key_file)
        if arguments.openai_key_file
        else None
    )
    if arguments.action is None:
        action, key = await _choose_action(arguments, console, key)
    else:
        action = Action(arguments.action)

    if action == Action.MCP_KEYS:
        if arguments.no_input or not sys.stdin.isatty():
            raise BootstrapError(
                "MCP credential setup requires a private terminal"
            )
        await asyncio.to_thread(
            mcp_credentials.configure, bootstrap.root / ".local", console
        )
        console.print("Run up to apply the MCP credential mounts.")
        return
    if action in {
        Action.INIT,
        Action.UP,
        Action.BUNDLE,
        Action.CERTIFICATES,
        Action.TRUST,
    }:
        state = await bootstrap.initialize(
            import_env=arguments.import_env, openai_key=key
        )
        console.print(
            f"Private configuration ready: {bootstrap.state}", markup=False
        )
        if arguments.trust_ca:
            await runtime.trust(bootstrap)
        if action == Action.INIT:
            console.print(
                "Next command: up. Existing local enrollment and keys are preserved."
            )
            if not state.openai_configured:
                console.print(
                    "No OpenAI key configured; add a provider before using Pengolo."
                )
            return
    if action in {Action.UP, Action.BUNDLE}:
        await prepare_bundle(bootstrap, console)
        if action == Action.BUNDLE:
            return
    if action == Action.UP:
        console.print("Starting Docker, private storage and the compiler…")
        await runtime.start(bootstrap, pull=not arguments.no_pull)
        console.print(
            f"Galadril ready: {bootstrap.environment()['AUTH_PUBLIC_ORIGIN']}",
            markup=False,
        )
        console.print("Test account: tenant --email demo@galadril.test")
    elif action == Action.DOWN:
        await runtime.run(
            (*bootstrap.compose_arguments(), "down"),
            environment=bootstrap.environment(),
            root=bootstrap.root,
        )
        console.print("Services stopped. Volumes and secrets are preserved.")
    elif action in {Action.DOCTOR, Action.STATUS}:
        await _inspect_services(
            bootstrap, console, check_login=action == Action.DOCTOR
        )
    elif action == Action.CERTIFICATES:
        await asyncio.to_thread(
            certificates, bootstrap.state / "identity", renew=True
        )
        console.print(
            "Certificates renewed, keys preserved. Restart TLS consumers with up."
        )
    elif action == Action.TRUST:
        if not arguments.trust_ca:
            await runtime.trust(bootstrap)
        console.print("Local CA installed in the trust store.")
    elif action == Action.TOKEN:
        if arguments.subject is None or arguments.tenant is None:
            raise BootstrapError(
                "token requires --subject and --tenant from an existing account"
            )
        console.print(
            f"15-minute JWT saved: {bootstrap.token(arguments.subject, arguments.tenant)}",
            markup=False,
        )
    elif action == Action.TENANT:
        await _enroll_tenant(arguments, bootstrap, console)


def main() -> None:
    arguments = parser().parse_args(namespace=Arguments())
    console = Console()
    try:
        with operation(arguments.action or "wizard"):
            asyncio.run(execute(arguments, console))
    except KeyboardInterrupt:
        console.print("Operation interrupted; existing data is preserved.")
        raise SystemExit(130) from None
    except (BootstrapError, tex_bundle.BundleError) as error:
        console.print(str(error), style="red", markup=False)
        raise SystemExit(1) from None
    except (OSError, ValueError, ValidationError, httpx.HTTPError) as error:
        console.print(
            f"Operation failed ({type(error).__name__}). Check doctor and local services.",
            style="red",
            markup=False,
        )
        raise SystemExit(1) from None
