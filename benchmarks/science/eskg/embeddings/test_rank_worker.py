"""Both private rankers operate on opaque ordinals only."""

import unittest
from io import BytesIO

from embeddings.rank_worker import (
    decode_order,
    encode_documents,
    encode_request,
    serve,
)

X = (1.0,) + (0.0,) * 1023
Y = (0.0,) + X[:-1]
DOCS = encode_documents((Y, X, X))


class RankTest(unittest.TestCase):
    def test_isolated_order_and_ties(self) -> None:
        for mode, lexical, expected in (
            ("dense", (), (1, 2, 0)),
            ("hybrid", (0, 2, 1), (0, 1, 2)),
            ("hybrid", (), (1, 2, 0)),
        ):
            out = BytesIO()
            serve(mode, BytesIO(DOCS + encode_request(X, lexical)), out)
            seal, order = out.getvalue().splitlines(True)
            self.assertEqual(seal, b"SEALED\n")
            self.assertEqual(decode_order(order, 3), expected)

    def test_arm_and_occurrence_integrity(self) -> None:
        for mode, lexical in (
            ("dense", (0,)),
            ("hybrid", (1, 1)),
            ("hybrid", (3,)),
            ("anything", ()),
        ):
            with self.assertRaises(ValueError):
                serve(
                    mode, BytesIO(DOCS + encode_request(X, lexical)), BytesIO()
                )
        for line in (
            b'{"order":[0,1]}\n',
            b'{"order":[0,1,1]}\n',
            b'{"order":[0,1,true]}\n',
        ):
            with self.assertRaises(ValueError):
                decode_order(line, 3)


if __name__ == "__main__":
    unittest.main()
