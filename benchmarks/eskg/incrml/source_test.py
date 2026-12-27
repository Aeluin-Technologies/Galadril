"""Archive admission controls independent of access to the public collections."""

import hashlib
import io
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.incrml.source import Archive, Entry, Table, extract


class SourceTest(unittest.TestCase):
    """Cover unordered TAR members, corrupt bindings and stale source metadata."""

    def test_pinned_sources(self) -> None:
        bodies = (
            b"id,cars\nalpha,2\nbeta,3\n",
            b"id,cars\nalpha,4\n",
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.tar.xz"
            with tarfile.open(path, "w:xz") as archive:
                for index in (1, 0):
                    body = bodies[index]
                    info = tarfile.TarInfo(f"data/{index}.csv")
                    info.size = len(body)
                    archive.addfile(info, io.BytesIO(body))
            members = tuple(
                Entry(
                    member=f"data/{index}.csv",
                    sha256=hashlib.sha256(body).hexdigest(),
                    version=index,
                    instant_us=10 + index,
                    table="cars",
                )
                for index, body in enumerate(bodies)
            )
            release = Archive(
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                members=members,
            )
            schema = (
                Table(name="cars", kind="csv", keys=("id",), values=("cars",)),
            )
            rows = extract(path, release, schema, 2)
            self.assertEqual(tuple(len(row.records) for row in rows), (2, 1))
            self.assertEqual(tuple(row.version for row in rows), (0, 1))
            for invalid in (
                release.model_copy(update={"sha256": "0" * 64}),
                release.model_copy(update={"members": members[:1]}),
                release.model_copy(
                    update={"members": (members[0], members[0])}
                ),
                release.model_copy(
                    update={
                        "members": (
                            members[0],
                            members[1].model_copy(update={"instant_us": 10}),
                        )
                    }
                ),
            ):
                with self.assertRaises(ValueError):
                    extract(path, invalid, schema, 2)


if __name__ == "__main__":
    unittest.main()
