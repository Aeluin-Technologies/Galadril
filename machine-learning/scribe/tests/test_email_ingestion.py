"""Protect the Mail ingestion-only parsing boundary."""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from galadril_scribe.contracts import Settings
from scribe_fixture_runtime import FixtureRuntime as Runtime


class EmailIngestionTest(unittest.TestCase):
    def test_attachment_parse_route_requires_private_key_and_never_embeds(
        self,
    ) -> None:
        import base64
        import hashlib
        import os
        import tempfile
        from pathlib import Path

        from fastapi import FastAPI
        from galadril_scribe.extension_ingestion import (
            install_extension_ingestion,
        )
        from galadril_scribe.retrieval_contracts import ParsedDocument, TextUnit

        async def run() -> None:
            parse = AsyncMock(
                return_value=ParsedDocument(
                    units=(
                        TextUnit(ordinal=0, text="Evidence", start=0, end=8),
                    )
                ),
            )
            embed = AsyncMock()
            app = FastAPI()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://scribe",
            ) as client:
                runtime = Runtime(
                    Settings(gateway_tools_url="http://gateway/tools"), client
                )
                with tempfile.TemporaryDirectory() as directory:
                    key = Path(directory) / "key"
                    key.write_text("k" * 48)
                    with patch.dict(
                        os.environ, {"EXTENSION_SERVICE_KEY_FILE": str(key)}
                    ):
                        install_extension_ingestion(app, runtime)
                with (
                    patch.object(type(runtime.documents), "parse", new=parse),
                    patch.object(type(runtime.documents), "embed", new=embed),
                ):
                    payload = {
                        "mime": "application/pdf",
                        "content": base64.b64encode(b"%PDF-test").decode(),
                        "checksum": hashlib.sha256(b"%PDF-test").hexdigest(),
                    }
                    denied_headers: tuple[list[tuple[bytes, bytes]], ...] = (
                        [],
                        [(b"x-extension-key", b"q" * 48)],
                        [
                            (b"x-extension-key", b"k" * 48),
                            (b"x-extension-key", b"k" * 48),
                        ],
                        [
                            (
                                b"x-extension-key",
                                "clé invalide".encode("latin-1"),
                            )
                        ],
                    )
                    for headers in denied_headers:
                        with self.subTest(header_count=len(headers)):
                            denied = await client.post(
                                "/internal/extensions/v1/parse",
                                json=payload,
                                headers=headers,
                            )
                            self.assertEqual(denied.status_code, 403)
                    parse.assert_not_awaited()
                    allowed = await client.post(
                        "/internal/extensions/v1/parse",
                        json=payload,
                        headers={"x-extension-key": "k" * 48},
                    )
                    self.assertEqual(allowed.status_code, 200)
                    parsed = ParsedDocument.model_validate_json(allowed.content)
                    self.assertEqual(parsed.units[0].text, "Evidence")
                    draft = await client.post(
                        "/utils/draft",
                        json={},
                        headers={"x-extension-key": "k" * 48},
                    )
                    self.assertEqual(draft.status_code, 404)
                    parse.assert_awaited_once()
                    embed.assert_not_awaited()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
