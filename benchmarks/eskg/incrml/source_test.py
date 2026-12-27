"""Archive admission controls independent of access to the public collections."""

import hashlib
import io
import json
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


class BoardsTest(unittest.TestCase):
    """Withdrawals require an explicit status on a known board."""

    def test_explicit_message_lifecycle(self) -> None:
        from eskg.incrml.traffic import Boards

        source = Boards()
        initial: dict[bytes, bytes] = {}
        source.project(
            b"<rssverkeersdata><rss_bord><abbameldanaam>x</abbameldanaam><inDienst>1</inDienst><technische_toestand><laatst_gewijzigd>other</laatst_gewijzigd></technische_toestand><bevestigde_boodschap><laatst_gewijzigd>t</laatst_gewijzigd></bevestigde_boodschap></rss_bord></rssverkeersdata>",
            initial,
        )
        self.assertEqual(len(initial), 1)
        withdrawn: dict[bytes, bytes] = {}
        source.project(
            b"<rssverkeersdata><rss_bord><abbameldanaam>x</abbameldanaam><inDienst>0</inDienst></rss_bord></rssverkeersdata>",
            withdrawn,
        )
        self.assertFalse(withdrawn)
        for bad in (
            b"<rssverkeersdata/>",
            b"<rssverkeersdata><rss_bord><abbameldanaam>x</abbameldanaam></rss_bord></rssverkeersdata>",
            b"<!DOCTYPE x><rssverkeersdata/>",
        ):
            with self.assertRaises(ValueError):
                source.project(bad, {})


class HistoryTest(unittest.TestCase):
    """A missing weather measurement never implies a historical deletion."""

    def test_weather_csv_identity(self) -> None:
        from eskg.incrml.weather import History

        source = History()
        a: dict[bytes, bytes] = {}
        b: dict[bytes, bytes] = {}
        header = b"FID,the_geom,code,timestamp,air_pressure,air_temperature,relative_humidity,precipitation,wind_speed,wind_direction,qc_flags\n"
        row = b"x,point,1,t,12,10,9,7,0,1,ok\n"
        source.project(header + row, a)
        source.project(header + row.replace(b"x,", b"other,"), b)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 1)
        for invalid in (
            row,
            header,
            header + row + row,
            header + row.replace(b"12", b"13"),
        ):
            with self.assertRaises(ValueError):
                source.project(invalid, {})

    def test_station_identity_changes(self) -> None:
        from eskg.incrml.weather import HEADER, WeatherKeys

        source = WeatherKeys()
        header = (",".join(HEADER) + "\n").encode()
        row = b"x,point,1,t,12,10,9,7,0,1,ok\n"
        source.inspect(header + row)
        result = source.inspect(header + row.replace(b"x,", b"y,"))
        self.assertEqual(result["fid_overlap"], 0)
        self.assertEqual(result["measurement_overlap"], 1)
        self.assertEqual(result["changed_measurements"], 0)

    def test_spool_rejects_lost_or_corrupt_history(self) -> None:
        from eskg.incrml.weather import recover, stash

        with TemporaryDirectory() as folder:
            source = Path(folder)
            identifier = stash(source, b"edition")
            self.assertEqual(stash(source, b"edition"), identifier)
            self.assertEqual(recover(source, identifier), b"edition")
            with self.assertRaises(ValueError):
                recover(source, b"../invalid")

    def test_require_immutable_observations(self) -> None:
        from eskg.incrml.weather import History

        source = History()
        a: dict[bytes, bytes] = {}
        source.add(a, "sample", b"v1")
        with self.assertRaises(ValueError):
            source.add(a, "sample", b"v1")
        with self.assertRaises(ValueError):
            source.add({}, "sample", b"v2")
        b: dict[bytes, bytes] = {}
        source.add(b, "sample", b"v1")
        self.assertEqual(a, b)


class ReleaseScheduleTest(unittest.TestCase):
    """Use only the filenames and sealed input bytes, irrespective of tar order."""

    def test_require_all_source_bytes_and_mappings(self) -> None:
        from eskg.incrml.release import capture, timestamped

        with TemporaryDirectory() as folder:
            path = Path(folder) / "control.tar.xz"
            early, late = "2023-07-08T10:01:15", "2023-07-08T10:02:15"
            with tarfile.open(path, "w:xz") as archive:
                metadata = json.dumps(
                    {
                        "steps": [
                            {
                                "parameters": {
                                    "mapping_file": f"shared/mapping_{stamp}.rml.ttl"
                                }
                            }
                            for stamp in (early, late)
                        ]
                    }
                ).encode()
                info = tarfile.TarInfo("control/metadata.json")
                info.size = len(metadata)
                archive.addfile(info, io.BytesIO(metadata))
                for stamp in (late, early):
                    for name in (stamp, f"mapping_{stamp}.rml.ttl"):
                        info = tarfile.TarInfo(f"control/data/shared/{name}")
                        info.size = 1
                        archive.addfile(info, io.BytesIO(b"x"))
            names = frozenset({"station"})
            result = capture(path, 2, names, timestamped, None)
            self.assertEqual([x[0] for x in result.manifest], [early, late])
            with self.assertRaises(ValueError):
                capture(path, 3, names, timestamped, None)

    def test_reject_reordered_manifest(self) -> None:
        from eskg.incrml.release import verify_manifest

        labels = ("2023-07-08T10:01:15", "2023-07-08T10:02:15")
        metadata = json.dumps(
            {
                "steps": [
                    {"parameters": {"mapping_file": f"mapping_{stamp}.rml.ttl"}}
                    for stamp in reversed(labels)
                ]
            }
        ).encode()
        with self.assertRaises(ValueError):
            verify_manifest(metadata, labels)

    def test_cannot_infer_all_pin_from_change(self) -> None:
        from eskg.incrml.release import Profile

        profile = Profile(
            changes="1" * 64,
            tables=(
                Table(
                    name="station", kind="json", keys=("id",), values=("count",)
                ),
            ),
        )
        with self.assertRaises(ValueError):
            profile.require_all()

    def test_all_requires_exact_source_digest_and_clock(self) -> None:
        from eskg.incrml.agreement import verify

        stamp = "2023-07-08T10:01:15"
        mapping = f"mapping_{stamp}.rml.ttl"
        metadata = json.dumps(
            {"steps": [{"parameters": {"mapping_file": mapping}}]}
        ).encode()
        commitment = hashlib.sha256(
            json.dumps(
                [(stamp, "boards", hashlib.sha256(b"raw").hexdigest())],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        with TemporaryDirectory() as root:
            path = Path(root) / "VVC-ALL.tar.xz"
            for body in (b"raw", b"bad", None):
                with tarfile.open(path, "w:xz") as archive:
                    for name, content in [
                        ("metadata.json", metadata),
                        (f"data/run_1/{mapping}", b"mapping"),
                        (f"data/run_1/{stamp}", body),
                    ]:
                        if content is None:
                            continue
                        entry = tarfile.TarInfo("VVC-ALL/" + name)
                        entry.size = len(content)
                        archive.addfile(entry, io.BytesIO(content))
                if body == b"raw":
                    verify(path, 1, "boards", commitment)
                else:
                    with self.assertRaises(ValueError):
                        verify(path, 1, "boards", commitment)

    def test_require_matched_mapping_per_capture(self) -> None:
        from eskg.incrml.release import timeline

        stamps: tuple[str, str] = ("2023-07-08T10:01:15", "2023-07-08T10:02:15")
        self.assertEqual(timeline(set(stamps), set(stamps), 2), stamps)
        invalid: tuple[tuple[set[str], set[str]], ...] = (
            (set(stamps), set[str]()),
            (set(stamps[:1]), set(stamps[:1])),
            (set(stamps), set(stamps[1:])),
            ({"bad"}, {"bad"}),
        )
        for data, mappings in invalid:
            with self.assertRaises(ValueError):
                timeline(data, mappings, 2)


if __name__ == "__main__":
    unittest.main()
