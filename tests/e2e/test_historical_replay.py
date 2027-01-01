"""Synthetic checks for the historical benchmark input boundary."""

import hashlib
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from historical_replay import (
    Admission,
    Findings,
    Material,
    Mode,
    Packet,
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
    def test_instants_across_seasonal_clock_changes(self) -> None:
        paris = ZoneInfo("Europe/Paris")
        early = datetime(2025, 10, 26, 2, 45, tzinfo=paris, fold=0)
        late = datetime(2025, 10, 26, 2, 15, tzinfo=paris, fold=1)
        stage = replace(SCOPE, cutoff=early)
        entry = replace(ENTRY, scope=stage, available=late)
        self.assertFalse(entry.eligible(stage))
        same_wall = replace(stage, cutoff=early.replace(fold=1))
        self.assertFalse(entry.eligible(same_wall))
        self.assertTrue(replace(entry, scope=same_wall).eligible(same_wall))
        self.assertFalse(
            replace(entry, scope=same_wall, applicable_until=late).eligible(
                same_wall
            )
        )
        self.assertTrue(
            replace(entry, available=early, applicable_until=late).eligible(
                stage
            )
        )
        gap = datetime(2025, 3, 30, 2, 15, tzinfo=paris)
        self.assertFalse(replace(ENTRY, available=gap).eligible(SCOPE))
        self.assertFalse(replace(ENTRY, applicable_until=gap).eligible(SCOPE))
        self.assertFalse(
            replace(
                ENTRY, scope=replace(SCOPE, cutoff=gap), available=gap
            ).eligible(replace(SCOPE, cutoff=gap))
        )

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

    def test_frozen_packet_cannot_be_relabelled_or_cross_stages(self) -> None:
        packet = Packet(SCOPE, (ENTRY,))
        pin = packet.digest()
        for bad in (
            Packet(SCOPE, (replace(ENTRY, key="redirect"),)),
            Packet(SCOPE, (replace(ENTRY, digest="0" * 64),)),
            Packet(SCOPE, (replace(ENTRY, access_proof="substitute"),)),
            Packet(replace(SCOPE, stage="other"), (ENTRY,)),
            Packet(SCOPE, (ENTRY, ENTRY)),
            Packet(SCOPE, ()),
        ):
            with self.assertRaises(PermissionError):
                bad.open(pin, granted, load)
        with self.assertRaises(PermissionError):
            Packet(SCOPE, (ENTRY, ENTRY)).digest()
        for unsafe in ("", " ", "line\x00break", "a" * 2049):
            raw = unsafe.encode()
            changed = Packet(
                SCOPE, (replace(ENTRY, digest=hashlib.sha256(raw).hexdigest()),)
            )
            with self.assertRaises(PermissionError):
                changed.open(changed.digest(), granted, lambda _k, b=raw: b)
        self.assertEqual(packet.open(pin, granted, load)[0].text, "Exhibit")

    def test_whole_packet_rechecked_before_exposure(self) -> None:
        second = replace(ENTRY, key="y")
        packet = Packet(SCOPE, (ENTRY, second))
        active = {"x", "y"}

        def changed(key: str) -> bytes:
            if key == "y":
                active.discard("x")
            return TEXT

        with self.assertRaises(PermissionError):
            packet.open(packet.digest(), lambda _s, key: key in active, changed)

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
