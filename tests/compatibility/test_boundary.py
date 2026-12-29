"""Rust hosts consume passive compatibility records with no wheel or generator."""

import sys
import unittest
from pathlib import Path


class PassiveContracts(unittest.TestCase):
    def test_consumers_use_only_passive_contracts(self) -> None:
        self.assertGreaterEqual(len(sys.argv[1:]), 7)
        for path in sys.argv[1:]:
            with self.subTest(path=path):
                data = Path(path).read_text()
                self.assertNotIn("//plugins:", data)
                self.assertNotIn("//plugins/tests:", data)
                self.assertNotIn("/src/galadril_plugins/", data)
                self.assertNotIn("@application_", data)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
