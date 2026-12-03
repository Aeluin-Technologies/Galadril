"""Checks local signing material and the public proxy's JWT claim contract."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import cast

import jwt

from infrastructure.dev.galadril_dev.bootstrap import mapping, records
from infrastructure.dev.galadril_dev.jwt import initialize, issue_token


class LocalJwtTest(unittest.TestCase):
    def test_generated_jwks_verifies_a_short_lived_tenant_token(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "jwt"
            initialize(directory)
            jwks = jwt.PyJWKSet.from_json((directory / "jwks.json").read_text())
            token = issue_token(directory, "local-user", "local-tenant")
            key = jwks.keys[0]
            claims = mapping(
                cast(
                    object,
                    jwt.decode(
                        token,
                        key,
                        algorithms=["ES256"],
                        issuer="https://aeluin.gravitalia.com",
                        audience="galadril",
                        options={
                            "require": ["exp", "iat", "nbf", "sub", "tenant_id"]
                        },
                    ),
                )
            )
            self.assertEqual(claims["sub"], "local-user")
            self.assertEqual(claims["tenant_id"], "local-tenant")
            expires, issued = claims["exp"], claims["iat"]
            assert type(expires) is int and type(issued) is int
            self.assertEqual(expires - issued, 900)
            self.assertLessEqual(issued, int(time.time()))

            header = mapping(cast(object, jwt.get_unverified_header(token)))
            self.assertEqual(header["kid"], key.key_id)
            public = mapping(
                cast(object, json.loads((directory / "jwks.json").read_text()))
            )
            self.assertNotIn("d", records(public["keys"])[0])
            self.assertEqual((directory.stat().st_mode & 0o777), 0o700)
            self.assertEqual(
                (directory / "signing-key.pem").stat().st_mode & 0o777, 0o600
            )

    def test_initialization_preserves_existing_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "jwt"
            initialize(directory)
            original = (directory / "signing-key.pem").read_bytes()
            with self.assertRaises(FileExistsError):
                initialize(directory)
            self.assertEqual(
                (directory / "signing-key.pem").read_bytes(), original
            )

    def test_token_requires_subject_and_tenant(self) -> None:
        for subject, tenant in (("", "tenant"), ("user", "")):
            with self.subTest(subject=subject, tenant=tenant):
                with self.assertRaises(ValueError):
                    issue_token(Path("missing"), subject, tenant)


if __name__ == "__main__":
    unittest.main()
