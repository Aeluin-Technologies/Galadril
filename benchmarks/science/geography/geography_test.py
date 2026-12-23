"""Controls for the coordinate-only baseline."""

import unittest

from pydantic import ValidationError

from science.geography.method import Coordinates, predict


class GeographyTests(unittest.TestCase):
    def test_exact_identity_and_local_collision(self) -> None:
        a, b, c = (1.0, 2.0), (2.0, 2.0), (1.0, 5.0)
        cohort = Coordinates(east=(a, b, c), flood=(b, (1.0, 2.001), a))
        result = predict(cohort)
        self.assertEqual(result.identity, (0, 1, 2, 1, 4, 0))
        self.assertNotEqual(result.identity[0], result.identity[3])
        self.assertGreater(result.east[0][1], result.east[0][2])
        self.assertEqual(result.east[0][1], result.east[1][0])

    def test_unknown_labels_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            Coordinates.model_validate_json(
                '{"east":[[1,2],[1,3],[2,4]],"flood":[[2,3],[1,2],[1,3]],"labels":[0]}'
            )

    def test_axis_permutation(self) -> None:
        pts = ((1.0, 2.0), (2.0, 2.0), (1.0, 5.0))
        reverse = tuple((b, a) for a, b in pts)
        self.assertEqual(
            predict(Coordinates(east=pts, flood=pts)).east,
            predict(Coordinates(east=reverse, flood=reverse)).east,
        )


if __name__ == "__main__":
    unittest.main()
