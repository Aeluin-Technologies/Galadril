"""Synthetic transport characterization. No private histories or grader required."""

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from embeddings.encoder import Quota, Usage, profile
from embeddings.worker import (
    decode_history,
    decode_query,
    decode_refusal,
    encode_history,
    encode_query,
    require_denied,
    serve,
)

X = (1.0,) + (0.0,) * 1023
HISTORY = (("école",), ("école",), ("w",))
REQUEST = encode_history(*HISTORY)
QUERY = encode_query("where?")


class Fake:
    profile = profile(False)
    meter = Usage()

    def prefix(self, text: str, limit: int = 512) -> str:
        self.meter = self.meter.debit(prefix=1)
        return text[:limit]

    def encode(
        self,
        texts: tuple[str, ...],
        *,
        query: bool = False,
        auxiliary: bool = False,
    ) -> tuple[tuple[float, ...], ...]:
        n = len(texts)
        self.meter = self.meter.debit(
            document=0 if query or auxiliary else n,
            query=n if query else 0,
            auxiliary=n if auxiliary else 0,
            probes=2 * n,
        )
        return (X,) * n


class WorkerTest(unittest.TestCase):
    def test_roundtrip(self) -> None:
        out = BytesIO()
        serve(Fake(), BytesIO(REQUEST + QUERY), out)
        packet, seal, answer = out.getvalue().splitlines(True)
        self.assertEqual(seal, b"SEALED\n")
        history = decode_history(packet, *HISTORY)
        self.assertEqual(history.vectors, (X,))
        self.assertEqual(history.extras, (X,))
        self.assertEqual(history.prefix_lengths, (5,))
        self.assertEqual(
            history.usage, Usage(document=1, auxiliary=1, probes=4, prefix=1)
        )
        question = decode_query(answer, history)
        self.assertEqual(question.vector, X)
        self.assertEqual(question.usage, history.usage.debit(probes=2, query=1))
        for bad in (
            packet[:-1],
            packet + packet,
            packet.replace(b"[5]", b"[6]"),
            packet.replace(b"AAAA", b"!!!!"),
            packet.replace(b'"query":0', b'"query":1'),
        ):
            with self.assertRaises(ValueError):
                decode_history(bad, *HISTORY)
        with self.assertRaises(ValueError):
            decode_query(answer.replace(b'"probes":6', b'"probes":2'), history)

    def test_framing(self) -> None:
        for bad in (
            REQUEST[:-1],
            QUERY,
            REQUEST + QUERY * 2,
            REQUEST + QUERY[:-1],
            REQUEST.replace(b"{", b'{"texts":[],'),
        ):
            with self.assertRaises(ValueError):
                serve(Fake(), BytesIO(bad), BytesIO())
        for bad_texts in ((), ("",), ("x", "y"), ("a" * 16385,)):
            with self.assertRaises(ValueError):
                encode_history(bad_texts, ("x",), ())

    def test_refusal_prevents_partial_release(self) -> None:
        class Denied(Fake):
            def prefix(self, text: str, limit: int = 512) -> str:
                self.meter = self.meter.debit(prefix=4)
                raise Quota("unsupported size")

        out = BytesIO()
        serve(Denied(), BytesIO(REQUEST), out)
        self.assertEqual(decode_refusal(out.getvalue()), Usage(prefix=4))
        for bad in (
            b"REFUSED",
            out.getvalue()[:-1],
            out.getvalue() * 2,
            b"REFUSED {}\n",
        ):
            with self.assertRaises(ValueError):
                decode_refusal(bad)

    def test_budget(self) -> None:
        maximum = Usage(document=2**21, auxiliary=2**21 - 1, probes=1)
        for key in ("document", "auxiliary", "probes", "query", "prefix"):
            with self.assertRaises(Quota):
                maximum.debit(**{key: 1})

    def test_readable_or_missing_source_is_not_denial(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "source"
            with self.assertRaises(FileNotFoundError):
                require_denied(path)
            path.touch()
            with self.assertRaises(RuntimeError):
                require_denied(path)


if __name__ == "__main__":
    unittest.main()
