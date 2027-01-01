"""Synthetic checks for the historical benchmark input boundary."""

import hashlib
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from historical_replay import (
    Admission,
    Findings,
    LegalWindow,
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

    def test_undated_authority_cannot_be_frozen_as_current_law(self) -> None:
        unverified = replace(ENTRY, kind=Material.AUTHORITY, version="v1")
        with self.assertRaises(PermissionError):
            Packet(SCOPE, (unverified,)).digest()

    def test_historical_law_is_bound_to_both_clocks(self) -> None:
        previous = NOW - timedelta(days=70)
        end = NOW - timedelta(days=31)
        window = LegalWindow(
            previous, previous.date(), end.date(), previous.date()
        )
        old = replace(
            ENTRY, kind=Material.AUTHORITY, version="a" * 64, law=window
        )
        packet = Packet(SCOPE, (old,))
        pin = packet.digest()
        self.assertEqual(packet.open(pin, granted, load)[0].law, window)
        self.assertFalse(replace(ENTRY, law=window).eligible(SCOPE))
        for changed in (
            replace(window, published=NOW + timedelta(microseconds=1)),
            replace(window, published=previous.replace(tzinfo=None)),
            replace(window, on=end.date()),
            replace(window, on=(previous - timedelta(days=1)).date()),
            replace(window, on=(NOW + timedelta(days=1)).date(), end=None),
            replace(window, end=previous.date()),
        ):
            with self.assertRaises(PermissionError):
                Packet(SCOPE, (replace(old, law=changed),)).digest()
        for changed in (
            replace(window, published=previous - timedelta(days=1)),
            replace(window, start=(previous - timedelta(days=1)).date()),
            replace(window, end=None),
            replace(window, on=(previous + timedelta(days=1)).date()),
        ):
            altered = Packet(SCOPE, (replace(old, law=changed),))
            self.assertNotEqual(altered.digest(), pin)
            with self.assertRaises(PermissionError):
                altered.open(
                    pin, granted, lambda _: self.fail("read before pin check")
                )
        self.assertFalse(
            replace(old, available=previous - timedelta(seconds=1)).eligible(
                SCOPE
            )
        )
        self.assertFalse(replace(old, applicable_until=NOW).eligible(SCOPE))

    def test_only_one_version_crosses_an_effective_date(self) -> None:
        published = NOW - timedelta(days=365)
        boundary = NOW.date() - timedelta(days=30)
        for i in range(-60, 32):
            on = boundary + timedelta(days=i)
            windows = (
                LegalWindow(published, published.date(), boundary, on),
                LegalWindow(published, boundary, None, on),
            )
            admitted = [
                j
                for j, w in enumerate(windows)
                if replace(
                    ENTRY, law=w, kind=Material.AUTHORITY, version="a" * 64
                ).eligible(SCOPE)
            ]
            self.assertEqual(admitted, [] if i > 30 else [int(i >= 0)])

    def test_judgment_requires_knowledge_not_an_effective_interval(
        self,
    ) -> None:
        act = NOW.date() - timedelta(days=100)
        ruling = NOW.date() - timedelta(days=10)
        law = LegalWindow(NOW, None, None, act, issued=ruling)
        entry = replace(
            ENTRY, law=law, kind=Material.AUTHORITY, version="a" * 64
        )
        self.assertTrue(entry.eligible(SCOPE))
        self.assertFalse(
            replace(entry, law=replace(law, end=NOW.date())).eligible(SCOPE)
        )
        self.assertFalse(
            replace(
                entry, law=replace(law, published=NOW + timedelta(seconds=1))
            ).eligible(SCOPE)
        )
        self.assertFalse(
            replace(
                entry, law=replace(law, issued=NOW.date() + timedelta(days=1))
            ).eligible(SCOPE)
        )

    def test_source_revocation_invalidates_an_earlier_batch(self) -> None:
        second = replace(ENTRY, key="y")
        packet = Packet(SCOPE, (ENTRY, second))
        pin = packet.digest()
        granted = {"x", "y"}

        def authorize(who: Scope, key: str) -> bool:
            return who == SCOPE and key in granted

        cached = packet.open(pin, authorize, load)
        self.assertEqual(len(cached), 2)
        granted.remove("x")
        with self.assertRaises(PermissionError):
            packet.reauthorize(pin, authorize)
        granted.add("x")
        packet.reauthorize(pin, authorize)
        with self.assertRaises(PermissionError):
            Packet(SCOPE, (second, ENTRY)).reauthorize(pin, authorize)
        public = replace(SCOPE, mode=Mode.PUBLIC)
        self.assertFalse(ENTRY.eligible(public))
        self.assertFalse(
            replace(
                ENTRY,
                scope=public,
                kind=Material.ATTRIBUTION,
                attribution="author",
            ).eligible(public)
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
        article = replace(
            ENTRY,
            kind=Material.AUTHORITY,
            version="a" * 64,
            law=LegalWindow(NOW, NOW.date(), None, NOW.date()),
        )
        self.assertEqual(
            read_passage(SCOPE, article, granted, load).version, "a" * 64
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
