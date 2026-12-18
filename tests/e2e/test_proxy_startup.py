"""Exercises the shipped E2E proxy mounts against the actual Docker runtime."""

import asyncio
import ssl
import tempfile
import unittest
from pathlib import Path

import httpx
from environment import CommandFailure, ComposeEnvironment

from infrastructure.envoy.testing import identity_files


def _loopback_address(output: str) -> str:
    """Parse the single IPv4 endpoint allocated by the fixture's port override."""
    address = output.strip()
    host, separator, port = address.rpartition(":")
    if (
        host != "127.0.0.1"
        or not separator
        or not 1 <= len(port) <= 5
        or not port.isascii()
        or not port.isdecimal()
        or not 1 <= int(port) <= 65535
    ):
        raise ValueError("Compose did not publish one IPv4 loopback endpoint")
    return address


async def _probe_proxy(
    client: httpx.AsyncClient, address: str
) -> httpx.Response:
    """Wait for the first TLS response within the original request budget."""
    # Compose --wait observes a running container before Envoy binds its
    # listener. Docker can close the forwarded socket during start_tls.
    async with asyncio.timeout(5.0):
        while True:
            try:
                return await client.post(
                    f"https://{address}/graphql",
                    json={"query": "{ __typename }"},
                )
            except httpx.ConnectError as error:
                if str(error) or isinstance(error.__cause__, ssl.SSLError):
                    raise
                await asyncio.sleep(0.1)


class ProxyStartupTest(unittest.IsolatedAsyncioTestCase):
    """Keeps proxy startup independent of the expensive application image build."""

    async def test_listener_can_start_after_port_publication(self) -> None:
        attempts = 0

        def connecting(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ConnectError("", request=request)
            return httpx.Response(401)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(connecting)
        ) as client:
            response = await _probe_proxy(client, "127.0.0.1:49153")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(attempts, 2)

    async def test_tls_and_http_errors_are_final(self) -> None:
        attempts = 0

        def rejected(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ConnectError(
                    "certificate verify failed", request=request
                ) from ssl.SSLCertVerificationError()
            return httpx.Response(503)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(rejected)
        ) as client:
            with self.assertRaises(httpx.ConnectError):
                await _probe_proxy(client, "127.0.0.1:49153")
            response = await _probe_proxy(client, "127.0.0.1:49153")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(attempts, 2)

    async def test_readonly_configuration_supports_proxy_startup(
        self,
    ) -> None:
        """Catches runc mount failures before starting Registry and SpiceDB."""
        environment = ComposeEnvironment()
        self.addAsyncCleanup(environment.close)
        try:
            await environment.prepare_configuration()
            await environment.assert_proxy_configuration()
            with tempfile.TemporaryDirectory(prefix="proxy-startup-") as path:
                override = Path(path) / "ports.yaml"
                override.write_text(
                    "services:\n  api-proxy:\n    ports: !override\n"
                    "      - 127.0.0.1::8080\n"
                )
                await environment.run_compose("up", override=override)
                address = _loopback_address(
                    await environment.run_compose("port", override=override)
                )
                trust = ssl.create_default_context(
                    cadata=identity_files()["identity/gateway/ca.pem"].decode(
                        "ascii"
                    )
                )
                async with httpx.AsyncClient(
                    verify=trust, timeout=5.0, trust_env=False
                ) as client:
                    response = await _probe_proxy(client, address)
            self.assertEqual(response.status_code, 401)
        except Exception as error:
            try:
                logs = await environment.run_compose("logs")
            except (CommandFailure, OSError) as diagnostic:
                logs = (
                    f"Envoy log collection failed ({type(diagnostic).__name__})"
                )
            raise AssertionError(
                f"Proxy startup failed; Envoy logs:\n{logs}"
            ) from error

    def test_proxy_address_requires_a_single_ephemeral_loopback_endpoint(
        self,
    ) -> None:
        self.assertEqual(
            _loopback_address("127.0.0.1:49153\n"), "127.0.0.1:49153"
        )
        for value in (
            "0.0.0.0:49153",
            "127.0.0.1:0",
            "127.0.0.1:81234",
            "127.0.0.1:81\n127.0.0.1:82",
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "IPv4 loopback"),
            ):
                _loopback_address(value)


if __name__ == "__main__":
    unittest.main()
