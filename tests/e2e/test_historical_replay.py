"""Synthetic checks for the historical benchmark input boundary."""

import hashlib
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from historical_replay import (
    Admission,
    Findings,
    Material,
    Mode,
    Scope,
    read_passage,
    score_findings,
)

NOW = datetime(2025, 6, 1, tzinfo=UTC)
SCOPE = Scope(
    "tenant", "lawyer", "cabinet", "case", "stage", NOW, Mode.ORIGINAL
)
TEXT = b"Exhibit"
ENTRY = Admission(
    SCOPE,
    "x",
    hashlib.sha256(TEXT).hexdigest(),
    Material.DOCUMENT,
    NOW,
    "receipt",
    "approval",
)


def granted(scope: Scope, key: str) -> bool:
    return scope == SCOPE and key == "x"


def load(_: str) -> bytes:
    return TEXT


class ReplayTest(unittest.TestCase):
    def test_isolation_precedes_read(self) -> None:
        def forbidden(_: str) -> bytes:
            self.fail("unavailable data reached reader")

        for scope in (
            replace(SCOPE, tenant="elsewhere"),
            replace(SCOPE, proceeding="other"),
            replace(SCOPE, principal="other"),
            replace(SCOPE, cabinet="other"),
            replace(SCOPE, stage="later"),
            replace(SCOPE, mode=Mode.ENRICHED),
        ):
            with self.assertRaises(PermissionError):
                read_passage(scope, ENTRY, granted, forbidden)
        for entry in (
            replace(ENTRY, approved_by=""),
            replace(ENTRY, access_proof=""),
            replace(ENTRY, available=None),
            replace(ENTRY, available=NOW + timedelta(seconds=1)),
            replace(ENTRY, available=NOW.replace(tzinfo=None)),
            replace(ENTRY, kind=Material.ATTRIBUTION),
            replace(ENTRY, kind=Material.WITHHELD),
            replace(ENTRY, kind=Material.AUTHORITY),
            replace(
                ENTRY,
                kind=Material.AUTHORITY,
                applicable_until=NOW,
                version="v1",
            ),
        ):
            with self.assertRaises(PermissionError):
                read_passage(SCOPE, entry, granted, forbidden)

    def test_derived_and_versioned_sources_stay_distinct(self) -> None:
        scope = replace(SCOPE, mode=Mode.ENRICHED)
        item = replace(
            ENTRY,
            scope=scope,
            kind=Material.ATTRIBUTION,
            attribution="opposing party",
        )
        passage = read_passage(
            scope, item, lambda s, k: s == scope and k == "x", load
        )
        self.assertEqual(passage.attribution, "opposing party")
        self.assertNotEqual(passage.kind, Material.DOCUMENT)
        article = replace(ENTRY, kind=Material.AUTHORITY, version="v1")
        self.assertEqual(
            read_passage(SCOPE, article, granted, load).version, "v1"
        )

    def test_revocation_even_on_cached_read(self) -> None:
        self.assertEqual(
            read_passage(SCOPE, ENTRY, granted, load).text, "Exhibit"
        )
        for answers in ((False,), (True, False)):
            checks = iter(answers)
            with self.assertRaises(PermissionError):
                read_passage(
                    SCOPE, ENTRY, lambda _s, _k, it=checks: next(it), load
                )
        with self.assertRaises(PermissionError):
            read_passage(SCOPE, ENTRY, granted, lambda _: b"changed")

    def test_denominators_and_hard_failures(self) -> None:
        baseline = Findings(
            eligible=10,
            recovered=9,
            unavailable=5,
            discovered=1,
            validated=1,
            invalid=0,
            supported=10,
            reviewed=10,
            required=8,
            present=6,
            lost=0,
            leaked=0,
        )
        result = score_findings(baseline)
        self.assertEqual(
            (result.recall, result.precision, result.coverage), (0.9, 1, 0.75)
        )
        self.assertTrue(result.passed)
        for invalid in (
            replace(baseline, invalid=1),
            replace(baseline, lost=1),
            replace(baseline, leaked=1),
            replace(baseline, validated=0),
            replace(baseline, eligible=0, recovered=0),
        ):
            self.assertFalse(score_findings(invalid).passed)
        with self.assertRaises(ValueError):
            score_findings(replace(baseline, recovered=11))


if __name__ == "__main__":
    unittest.main()
