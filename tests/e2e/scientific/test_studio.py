"""Negative controls for the Studio dashboard revision admitted to Chromium."""

import json
import unittest

from scientific.studio import saved_revision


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


if __name__ == "__main__":
    unittest.main()
