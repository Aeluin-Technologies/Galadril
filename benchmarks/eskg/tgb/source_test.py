"""Reject damaged archives, ambiguous projections and missing node types."""

import unittest
from io import BytesIO
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from eskg.tgb.source import Dataset, inspect_archive


def archive(*names: str) -> BytesIO:
    """Supply small deterministic archive contents without network access."""
    data = BytesIO()
    with ZipFile(data, "w", compression=ZIP_STORED) as target:
        for name in names:
            target.writestr(name, b"ts,head,tail,relation\n1,2,3,4\n")
    return data


class ArchiveTest(unittest.TestCase):
    def test_require_exactly_one_edge_list_and_all_type_tables(self) -> None:
        edge = "tkgl-polecat_edgelist.csv"
        with ZipFile(archive(edge, "unused.pkl")) as source:
            self.assertEqual(
                inspect_archive(source, Dataset.POLECAT).edges, edge
            )
        for data in (
            archive("thgl-github_edgelist.csv"),
            archive(edge, "second/" + edge),
            archive(edge, "../bad"),
            archive("wrong.csv"),
        ):
            with ZipFile(data) as source, self.assertRaises(ValueError):
                inspect_archive(
                    source,
                    Dataset.GITHUB
                    if source.namelist()[0].startswith("thgl")
                    else Dataset.POLECAT,
                )

    def test_crc_failure_in_an_ignored_file_is_fatal(self) -> None:
        data = archive("unused.pkl", "tkgl-polecat_edgelist.csv")
        damaged = data.getvalue().replace(b"1,2,3,4", b"2,2,3,4", 1)
        with ZipFile(BytesIO(damaged)) as source, self.assertRaises(BadZipFile):
            inspect_archive(source, Dataset.POLECAT)


if __name__ == "__main__":
    unittest.main()
