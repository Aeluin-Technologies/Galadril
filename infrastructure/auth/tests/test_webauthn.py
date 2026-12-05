"""Checks the software authenticator used by the SSO and browser suites."""

import hashlib
import unittest
from typing import cast

from fido2.utils import websafe_decode, websafe_encode
from fido2.webauthn import (
    AttestationObject,
    AuthenticatorData,
    CollectedClientData,
)

from infrastructure.auth.tests.webauthn import VirtualAuthenticator


def encoded_field(response: dict[str, object], name: str) -> bytes:
    fields = response["response"]
    if not isinstance(fields, dict):
        raise AssertionError("Expected a WebAuthn response")
    value = cast(dict[object, object], fields).get(name)
    if not isinstance(value, str):
        raise AssertionError(f"Expected a WebAuthn response field {name}")
    return websafe_decode(value)


class VirtualAuthenticatorTest(unittest.TestCase):
    def test_registration_and_assertion_use_the_same_origin_bound_credential(
        self,
    ) -> None:
        authenticator = VirtualAuthenticator()
        origin = "https://identity.test"
        challenge = b"fixture challenge"
        options = {"challenge": websafe_encode(challenge)}
        registration = authenticator.respond(
            {"operation": "registration", "options": options}, origin
        )
        enrollment = AttestationObject(
            encoded_field(registration, "attestationObject")
        )
        credential = enrollment.auth_data.credential_data
        self.assertIsNotNone(credential)
        assert credential is not None
        self.assertEqual(enrollment.auth_data.counter, 0)
        self.assertTrue(enrollment.auth_data.is_user_verified())

        assertion = authenticator.respond(
            {"operation": "authentication", "options": options},
            origin,
            verified=False,
        )
        client = CollectedClientData(encoded_field(assertion, "clientDataJSON"))
        data = AuthenticatorData(encoded_field(assertion, "authenticatorData"))
        self.assertEqual(assertion["id"], registration["id"])
        self.assertEqual(client.challenge, challenge)
        self.assertEqual(client.origin, origin)
        self.assertEqual(
            data.rp_id_hash, hashlib.sha256(b"identity.test").digest()
        )
        self.assertEqual(data.counter, 1)
        self.assertTrue(data.is_user_present())
        self.assertFalse(data.is_user_verified())
        credential.public_key.verify(
            data + client.hash, encoded_field(assertion, "signature")
        )

    def test_fixture_refuses_an_unrecognized_operation(self) -> None:
        with self.assertRaisesRegex(
            ValueError, "Unsupported WebAuthn operation"
        ):
            VirtualAuthenticator().respond(
                {"operation": "unrecognized", "options": {"challenge": "YWJj"}},
                "https://identity.test",
            )

    def test_fixture_refuses_to_coerce_a_non_string_challenge(self) -> None:
        with self.assertRaisesRegex(TypeError, "nonempty WebAuthn challenge"):
            VirtualAuthenticator().respond(
                {"operation": "registration", "options": {"challenge": 1234}},
                "https://identity.test",
            )


if __name__ == "__main__":
    unittest.main()
