"""Private wire contract exercises using synthetic data only."""

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from official import prepare
from official_client import (
    HiddenError,
    MissingSeeds,
    Refused,
    auxiliary,
    documents,
    question,
    ranking,
)
from worker import denied, exchange

_TEXTS = ("Alice", "Bob", "Bob")
_FACTS = ((("Alice", "knows", "BOB!"),), (), ())
_VECTOR = (1.0,) + (0.0,) * 1023
_PROFILE = "c" * 64


def history() -> bytes:
    """One complete document frame with one duplicated occurrence."""
    return documents(_TEXTS, _FACTS, (_VECTOR,) * 3, (_VECTOR,) * 3, _PROFILE)


class Channel(unittest.TestCase):
    """Seal once and require EOF after one query."""

    def test_canaries(self) -> None:
        """All three distinct canaries must actively refuse reads."""
        paths = tuple(map(Path, ("source", "grader", "sibling")))
        with patch.object(Path, "open", side_effect=PermissionError) as probe:
            self.assertTrue(denied(paths))
            self.assertEqual(probe.call_count, 3)
            self.assertFalse(denied(paths[:2]))
            self.assertFalse(denied((paths[0],) * 3))
        with patch.object(Path, "open", side_effect=FileNotFoundError):
            self.assertFalse(denied(paths))
        with patch.object(Path, "open", return_value=BytesIO()):
            self.assertFalse(denied(paths))

    def test_inventory(self) -> None:
        """Reproduce the exact Scribe embedding inputs including canonical aliases."""
        for terms in (
            _FACTS,
            ((), (), ()),
            ((("Été", "at", "Lyon!"), ("été", "AT", "lyon")), (), ()),
        ):
            expected = tuple(
                dict.fromkeys(
                    t for t in prepare(_TEXTS, terms).inputs if t not in _TEXTS
                )
            )
            self.assertEqual(auxiliary(_TEXTS, terms), expected)

    def test_exchange(self) -> None:
        """One successful transfer with no raw values in the response."""
        sink = BytesIO()
        with TemporaryDirectory() as root:
            exchange(
                Path(root),
                BytesIO(history() + question("Where?", _VECTOR)),
                sink,
            )
            self.assertFalse(list(Path(root).iterdir()))
        sealed, result = sink.getvalue().splitlines()
        self.assertEqual(sealed, b"SEALED")
        self.assertNotIn(b"Alice", result)
        value = ranking(result)
        self.assertTrue(value.used_graph)
        self.assertEqual(sorted(value.order), [0, 1, 2])
        self.assertEqual(value.aliases, 1)

    def test_errors(self) -> None:
        """No leaked message, replay, incomplete seal, or silent dense downgrade."""
        query = question("Where?", _VECTOR)
        for payload, reason in (
            (b"{}\n", Refused),
            (history() + query + query, Refused),
            (history() + query, HiddenError),
        ):
            with (
                TemporaryDirectory() as root,
                patch(
                    "galadril_scribe.official_hipporag._Recognition.__call__",
                    side_effect=ValueError("private"),
                ),
            ):
                sink = BytesIO()
                exchange(Path(root), BytesIO(payload), sink)
                self.assertNotIn(b"private", sink.getvalue())
                with self.assertRaises(reason):
                    ranking(sink.getvalue().splitlines()[-1])
        with self.assertRaises(MissingSeeds):
            ranking(b"MISSING_SEEDS")

    def test_bad_values(self) -> None:
        """Reject invalid framing, profile, duplicate aliases and vector dimensions."""
        for result in (
            b"{}",
            b'{"order":[0,0],"upstream_order":[0,1],"used_graph":false,"aliases":0}',
            b"DENIED",
        ):
            with self.assertRaises(Refused):
                ranking(result)
        with self.assertRaises(Refused):
            question("q", _VECTOR[:-1])
        with self.assertRaises(Refused):
            documents(_TEXTS, _FACTS, (_VECTOR,) * 3, (_VECTOR,) * 3, "c")
        with self.assertRaises(Refused):
            documents(
                _TEXTS,
                _FACTS,
                (_VECTOR, _VECTOR, _VECTOR[::-1]),
                (_VECTOR,) * 3,
                _PROFILE,
            )


if __name__ == "__main__":
    unittest.main()
