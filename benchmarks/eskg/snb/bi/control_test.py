"""Contract checks for the pinned BI adapter."""

import gzip
import unittest
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

import duckdb
from eskg.snb.bi.archive import member_path
from eskg.snb.bi.load import (
    adapt,
    apply_projection,
    copy_relation,
    deletions,
    project_relation,
)
from eskg.snb.bi.parameters import VARIANTS, days
from eskg.snb.bi.queries import bind


class ControlTest(unittest.TestCase):
    """Refuse cross-scale and ambiguous source layouts."""

    def test_parameters_are_bound(self) -> None:
        template = "SELECT :tag, :tag, ':delta hour'::interval WHERE 'ab' IN :languages"
        sql, params = bind(
            template,
            {
                "tag:STRING": "x';--",
                "delta:INT": "4",
                "languages:STRING[]": "ab;cd",
            },
        )
        self.assertNotIn("x';--", sql)
        self.assertEqual(params, ["x';--", "x';--", 4, "ab", "cd"])
        with self.assertRaises(ValueError):
            bind("SELECT :tag", {"tag:TIMESTAMP": "0"})
        with self.assertRaises(ValueError):
            bind("SELECT :tag", {"value:STRING": "0"})

    def test_dialect_and_cascade_guard(self) -> None:
        self.assertEqual(adapt("SELECT FORCEORDER(a=b)"), "SELECT (a=b)")
        self.assertEqual(
            adapt("CREATE TABLE a(i INT) WITH (storage = paged);"),
            "CREATE TABLE a(i INT);",
        )
        with self.assertRaises(ValueError):
            deletions("DELETE FROM Message")

    def test_frozen_cascade_covers_descendants_and_merged_edges(self) -> None:
        with duckdb.connect() as db:
            db.execute("""
                CREATE TABLE Message(MessageId BIGINT, ParentMessageId BIGINT);
                INSERT INTO Message VALUES (1,NULL), (2,1), (3,2), (4,NULL), (5,4);
                CREATE TABLE Person_likes_Message AS SELECT MessageId FROM Message;
                CREATE TABLE Message_hasTag_Tag AS SELECT MessageId FROM Message;
                CREATE TABLE Post_Delete_candidates_unique AS SELECT 1 AS id;
                CREATE TABLE Comment_Delete_candidates AS SELECT 2 AS id;
                CREATE TABLE Forum_hasTag_Tag AS SELECT 1 AS ForumId;
                CREATE TABLE Forum_Delete_candidates_unique AS SELECT 1 AS id;
            """)
            db.execute(
                deletions(
                    "DELETE FROM Message\nUSING Post_Delete_candidates_unique -- DEL8: end"
                )
            )
            for table in (
                "Message",
                "Person_likes_Message",
                "Message_hasTag_Tag",
            ):
                self.assertEqual(
                    db.execute(
                        f"SELECT MessageId FROM {table} ORDER BY 1"
                    ).fetchall(),
                    [(4,), (5,)],
                )
            self.assertEqual(
                db.execute("SELECT * FROM Forum_hasTag_Tag").fetchall(), []
            )

    def test_copy_symmetric_friendships(self) -> None:
        with TemporaryDirectory(dir="/tmp") as folder, duckdb.connect() as db:
            path = Path(folder)
            with gzip.open(
                path / "part-0.csv.gz", "wt", encoding="utf-8"
            ) as file:
                file.write(
                    "creationDate|Person1Id|Person2Id\n2012-01-01T00:00:00.000+00:00|7|9\n"
                )
            db.execute(
                "CREATE TABLE Person_knows_Person(creationDate TIMESTAMPTZ, Person1Id BIGINT, Person2Id BIGINT)"
            )
            self.assertEqual(
                copy_relation(db, "Person_knows_Person", path, True), 1
            )
            self.assertEqual(
                db.execute(
                    "SELECT Person1Id, Person2Id FROM Person_knows_Person ORDER BY 1"
                ).fetchall(),
                [(7, 9), (9, 7)],
            )

    def test_static_foreign_keys_are_recovered_by_identity(self) -> None:
        with TemporaryDirectory(dir="/tmp") as folder, duckdb.connect() as db:
            root = Path(folder)
            for name, body in (
                (
                    "Organisation",
                    "id|type|name|url\n2|Company|A|u\n1|Company|B|v\n",
                ),
                (
                    "Organisation_isLocatedIn_Place",
                    "OrganisationId|PlaceId\n1|4\n2|3\n",
                ),
            ):
                (root / name).mkdir()
                with gzip.open(
                    root / name / "part-0.csv.gz", "wt", encoding="utf-8"
                ) as file:
                    file.write(body)
            db.execute(
                "CREATE TABLE Organisation(id BIGINT, type TEXT, name TEXT, url TEXT, LocationPlaceId BIGINT NOT NULL)"
            )
            self.assertEqual(
                project_relation(db, root, "Organisation", None), 2
            )
            self.assertEqual(
                db.execute(
                    "SELECT id, LocationPlaceId FROM Organisation ORDER BY id"
                ).fetchall(),
                [(1, 4), (2, 3)],
            )

    def test_timestamp_capture_preserves_instant_without_optional_timezone_library(
        self,
    ) -> None:
        template = "SELECT Forum.creationDate AS \"forum.creationDate\" FROM (VALUES (TIMESTAMPTZ '2011-01-02 00:01:02.321+03:00')) AS Forum(creationDate)"
        sql, params = bind(template, {})
        with duckdb.connect() as db:
            value = db.execute(sql, params).fetchone()
            self.assertEqual(value, ("2011-01-01T21:01:02.321+00:00",))

    def test_small_seeds_preserve_large_recursive_identifiers(self) -> None:
        template = "WITH RECURSIVE path(id) AS (SELECT :id UNION ALL SELECT 19791209304169 FROM path WHERE id=1) SELECT max(id) FROM path"
        sql, params = bind(template, {"id:ID": "1"})
        with duckdb.connect() as db:
            self.assertEqual(
                db.execute(sql, params).fetchone(), (19791209304169,)
            )

    def test_mismatch_refuses_the_whole_projection(self) -> None:
        with TemporaryDirectory(dir="/tmp") as folder, duckdb.connect() as db:
            root = Path(folder)
            for name, body in (
                ("Organisation", "id|type|name|url\n2|Company|A|u\n"),
                (
                    "Organisation_isLocatedIn_Place",
                    "OrganisationId|PlaceId\n2|4\n2|3\n",
                ),
            ):
                (root / name).mkdir()
                with gzip.open(
                    root / name / "part-0.csv.gz", "wt", encoding="utf-8"
                ) as file:
                    file.write(body)
            db.execute(
                "CREATE TABLE Organisation(id BIGINT, type TEXT, name TEXT, url TEXT, LocationPlaceId BIGINT NOT NULL)"
            )
            with self.assertRaises(ValueError):
                project_relation(db, root, "Organisation", None)

    def test_daily_staging_cannot_publish_before_commit(self) -> None:
        with TemporaryDirectory(dir="/tmp") as folder, duckdb.connect() as db:
            root = Path(folder)
            day = "2012-11-29"
            for name, body in (
                ("Forum", "creationDate|id|title\n2012-11-29|9|group\n"),
                (
                    "Forum_hasModerator_Person",
                    "creationDate|ForumId|PersonId\n2012-11-29|9|12\n",
                ),
            ):
                part = root / name / f"batch_id={day}"
                part.mkdir(parents=True)
                with gzip.open(
                    part / "part-0.csv.gz", "wt", encoding="utf-8"
                ) as file:
                    file.write(body)
            db.execute(
                "CREATE TABLE Forum(creationDate TIMESTAMPTZ,id BIGINT,title TEXT,ModeratorPersonId BIGINT)"
            )
            self.assertEqual(project_relation(db, root, "Forum", day), 1)
            self.assertEqual(db.execute("SELECT id FROM Forum").fetchall(), [])
            db.execute("BEGIN")
            self.assertEqual(apply_projection(db, "Forum"), 1)
            self.assertEqual(
                db.execute(
                    "SELECT id, ModeratorPersonId FROM Forum"
                ).fetchall(),
                [(9, 12)],
            )
            db.execute("ROLLBACK")
            self.assertEqual(db.execute("SELECT id FROM Forum").fetchall(), [])

    def test_schedule(self) -> None:
        self.assertEqual(len(set(VARIANTS)), 28)
        self.assertEqual(len(days()), 33)
        self.assertEqual(days()[0], "2012-11-29")
        self.assertEqual(days()[-1], "2012-12-31")

    def test_layout(self) -> None:
        name = "bi-sf1-composite-projected-fk/graphs/csv/bi/composite-projected-fk/inserts/dynamic/Post/batch_id=2012-11-29/part-01.csv.gz"
        self.assertEqual(
            member_path(PurePosixPath(name), 1, "batch"),
            PurePosixPath(
                "inserts/dynamic/Post/batch_id=2012-11-29/part-01.csv.gz"
            ),
        )
        for bad in (
            name.replace("sf1", "sf10"),
            name.replace("Post", ".."),
            name.replace("Post", "Post'"),
            name.replace("csv.gz", "sh"),
        ):
            with self.assertRaises(ValueError):
                member_path(PurePosixPath(bad), 1, "batch")


if __name__ == "__main__":
    unittest.main()
