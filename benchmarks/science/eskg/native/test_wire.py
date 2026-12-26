"""Synthetic matched native framing controls."""

import unittest

from wire import documents, question, ranking

AXIS = (1.0,) + 1023 * (0.0,)


class WorkerWire(unittest.TestCase):
    """Enforce exact orientation and data-only framing."""

    def test_alignment(self) -> None:
        """Preserve duplicate text and unrounded coordinates."""
        self.assertEqual(documents(("a", "a"), ()), b"2 0\na\na\n")
        row = b"1.0" + 1023 * b" 0.0" + b"\n"
        self.assertEqual(documents(("a",), (AXIS,)), b"1 1024\na\n" + row)
        self.assertEqual(question("q", AXIS), b"q\n" + row)
        self.assertEqual(question("q", ()), b"q\n")

    def test_reject(self) -> None:
        """Prevent command injection and zero-vector substitution."""
        for content in ((), ("x\ny",), ("a\rb",), (" ",), ("x",) * 129):
            with self.assertRaises(ValueError):
                documents(content, ())
        for vector in (
            (1.0,),
            1024 * (0.0,),
            (float("nan"),) + AXIS[1:],
            (float("inf"),) + AXIS[1:],
        ):
            with self.assertRaises(ValueError):
                question("q", vector)
        with self.assertRaises(ValueError):
            documents(("a", "b"), (AXIS,))
        with self.assertRaises(ValueError):
            documents(("a",), ((),))

    def test_ordinal(self) -> None:
        """The caller has removed exactly one trailing frame delimiter."""
        self.assertEqual(ranking(b"", 1), ())
        self.assertEqual(ranking(b"2 0", 3), (2, 0))
        for bad in (b"3", b"1 1", b"-1", b"0\n", b"01", b"1  2", b"\xff"):
            with self.assertRaises(ValueError):
                ranking(bad, 3)


if __name__ == "__main__":
    unittest.main()
