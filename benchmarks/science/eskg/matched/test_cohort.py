"""Fixed-roster checks over invented JSON histories only."""

import mmap
import tempfile
import textwrap
import unittest

from cohort import load, positions
from measure import History


def history() -> History:
    """An empty, invented abstention with no session data."""
    return History(
        question_id="unit_abs",
        question_type="unit",
        question="opaque",
        question_date="2020/01/01 (Wed) 10:00",
        answer="unknown",
        answer_session_ids=[],
        haystack_sessions=[],
        haystack_dates=[],
        haystack_session_ids=[],
    )


class CohortTest(unittest.TestCase):
    def test_synthetic_source(self) -> None:
        """Boundary framing must accept exactly 500 independent JSON objects."""
        with tempfile.TemporaryFile() as output:
            example = textwrap.indent(
                history().model_dump_json(indent=4), "    "
            )
            output.write(("[\n" + ",\n".join([example] * 500) + "\n]").encode())
            output.flush()
            with mmap.mmap(output.fileno(), 0, access=mmap.ACCESS_READ) as data:
                indices = positions(data)
                self.assertEqual(len(indices), 500)
                self.assertEqual(load(data, indices[0]), history())
                self.assertEqual(load(data, indices[-1]), history())
            output.seek(0)
            output.write(b"!")
            output.flush()
            with mmap.mmap(output.fileno(), 0, access=mmap.ACCESS_READ) as data:
                with self.assertRaises(ValueError):
                    positions(data)


if __name__ == "__main__":
    unittest.main()
