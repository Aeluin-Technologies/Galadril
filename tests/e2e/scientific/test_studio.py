"""Negative controls for the Studio dashboard revision admitted to Chromium."""

import base64
import json
import unittest
from collections.abc import Mapping
from dataclasses import replace
from unittest.mock import patch

from scientific.gateway import Deployment
from scientific.outcomes import Outcome
from scientific.provision import Lane
from scientific.readings import Reading
from scientific.studio import saved_revision, verify_studio


class StudioTest(unittest.TestCase):
    def test_only_new_private_dashboard_matching_the_lane(self) -> None:
        item: dict[str, object] = {
            "id": "science_run",
            "definition": {"title": "Scientific science.machine"},
            "owned": True,
            "shared": False,
            "previous": None,
            "revision": "a" * 64,
        }

        def revision(**changes: object) -> str:
            return saved_revision(
                {"saveAnalyticalDashboard": json.dumps({**item, **changes})},
                "science_run",
                "science.machine",
            )

        self.assertEqual(revision(), "a" * 64)
        for field, value in (
            ("id", "another"),
            ("shared", True),
            ("owned", False),
            ("previous", "b" * 64),
            ("revision", ""),
            ("definition", {"title": "Scientific science.river"}),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                revision(**{field: value})


def _token(user: str, tenant: str) -> str:
    """Exercise the fixture claim parser without contacting an issuer."""
    claims = json.dumps(
        {
            "sub": user,
            "tenant_id": tenant,
            "token_use": "access",
            "acr": "urn:galadril:webauthn:uv",
            "mfa_generation": 1,
            "iss": "https://aeluin.gravitalia.com",
            "aud": "galadril",
            "exp": 4102444800,
        }
    )
    payload = base64.urlsafe_b64encode(claims.encode()).decode().rstrip("=")
    return f"fixture.{payload}.unsigned"


class StudioBoundaryTest(unittest.IsolatedAsyncioTestCase):
    """Record both transport boundaries while running the real projection checks."""

    def setUp(self) -> None:
        self.pin = Deployment(
            tenant="isolated_e2e_tenant",
            worker="science_right",
            user="actor",
            connection="feed",
            selection="batch",
            connector="http",
            group="science",
            pipeline="observations",
            revision="a" * 40,
            source="samples",
            ontology="science.river",
            symbol="Subject",
            catalog="fixture",
        )
        self.lane = Lane(
            self.pin.tenant,
            "private-lane-token",
            self.pin.revision,
            self.pin.ontology,
            "active-generation",
        )
        self.outcome = Outcome(
            lane=self.lane,
            readings=(
                Reading(42, "t42", "event42", "entity", "identity", {"x0": 17}),
            ),
            definition=json.dumps({"title": "Scientific science.river"}),
            cache_key="private-cache",
            observations=1,
            causal_links=0,
            within_quarter_hour=True,
            pins=("b" * 64, "c" * 64),
            snapshots=("d" * 64, "e" * 64),
        )
        self.saves: list[tuple[str, str, Mapping[str, object] | None]] = []
        self.launches: list[tuple[str, Mapping[str, object]]] = []
        self.shared = False
        self.actor = (self.pin.tenant, self.pin.user)
        self.tokens = {self.actor: _token(self.pin.user, self.pin.tenant)}
        self.enterContext(patch("authentication._tokens", self.tokens))
        self.enterContext(
            patch(
                "authentication._browser_cookies",
                {
                    self.actor: [{"name": "session", "value": "own"}],
                    ("debug_tenant", self.pin.user): [
                        {"name": "session", "value": "foreign"}
                    ],
                },
            )
        )
        self.enterContext(
            patch("scientific.studio.run_browser_suite", self._browser)
        )

    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        """Return a serialized Gateway envelope with an independent revision."""
        self.saves.append((token, query, variables))
        return {
            "saveAnalyticalDashboard": json.dumps(
                {
                    "id": "science_run",
                    "definition": {"title": "Scientific science.river"},
                    "owned": True,
                    "shared": self.shared,
                    "previous": None,
                    "revision": "f" * 64,
                }
            )
        }

    async def _browser(self, spec: str, fixture: Mapping[str, object]) -> None:
        self.launches.append((spec, fixture))

    async def test_only_allowlisted_projection_reaches_browser(self) -> None:
        await verify_studio(
            self, self.pin, "science_run", self.outcome, "science.machine"
        )
        (save,) = self.saves
        token, query, variables = save
        self.assertEqual(token, self.tokens[self.actor])
        self.assertIn(
            "saveAnalyticalDashboard(id:$id,definition:$definition,shared:false)",
            "".join(query.split()),
        )
        self.assertEqual(
            variables,
            {"id": "science_run", "definition": self.outcome.definition},
        )
        self.assertEqual(
            self.launches,
            [
                (
                    "scientific-live.spec.ts",
                    {
                        "cookies": [{"name": "session", "value": "own"}],
                        "tenant": "isolated_e2e_tenant",
                        "user": "actor",
                        "source": "science_run",
                        "pipeline": "observations",
                        "publication": "a" * 40,
                        "ontology": "science.river",
                        "peer": "science.machine",
                        "revision": "f" * 64,
                        "generation": "active-generation",
                        "snapshot": "b" * 64,
                        "event": "event42",
                        "coordinate": "t42",
                    },
                )
            ],
        )

    async def test_foreign_session_cannot_save_or_open(self) -> None:
        for token in (
            _token("other", self.pin.tenant),
            _token(self.pin.user, "debug_tenant"),
        ):
            self.tokens[self.actor] = token
            with self.assertRaises(ValueError):
                await verify_studio(
                    self,
                    self.pin,
                    "science_run",
                    self.outcome,
                    "science.machine",
                )
        self.assertFalse(self.saves)
        self.assertFalse(self.launches)

    async def test_reject_mismatched_or_empty_evidence_before_save(
        self,
    ) -> None:
        for lane in (
            replace(self.lane, tenant="debug_tenant"),
            replace(self.lane, pipeline="other"),
            replace(self.lane, revision="x" * 40),
            replace(self.lane, ontology="science.machine"),
        ):
            with self.assertRaises(ValueError):
                await verify_studio(
                    self,
                    self.pin,
                    "science_run",
                    replace(self.outcome, lane=lane),
                    "science.machine",
                )
        for outcome, peer in (
            (self.outcome, ""),
            (self.outcome, self.pin.ontology),
            (replace(self.outcome, readings=()), "science.machine"),
        ):
            with self.assertRaises(ValueError):
                await verify_studio(
                    self, self.pin, "science_run", outcome, peer
                )
        self.assertFalse(self.saves)
        self.assertFalse(self.launches)

    async def test_shared_response_never_reaches_browser(self) -> None:
        self.shared = True
        with self.assertRaises(ValueError):
            await verify_studio(
                self, self.pin, "science_run", self.outcome, "science.machine"
            )
        self.assertEqual(len(self.saves), 1)
        self.assertFalse(self.launches)


if __name__ == "__main__":
    unittest.main()
