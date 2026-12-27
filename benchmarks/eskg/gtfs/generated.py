"""Madrid publisher image generation in a networkless disposable container."""

import csv
import hashlib
import io
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from tarfile import TarFile

from eskg.gtfs.scenarios import TABLES, profiles
from eskg.gtfs.seed import Record, Tables
from eskg.gtfs.source import COMMIT

IMAGE = (
    "docker.io/oegdataintegration/gtfs-bench@sha256:"
    "f7b93f4491de1dfc58d4d86d1bbf61137046aea3a2e2b78c098fed35e6d8b460"
)
_GENERATE = """
set -eu
cd /repository/gtfs-bench
revision=$(git rev-parse HEAD)
echo "GTFS embedded revision $revision" >&2
test "$revision" = "$1"
git diff --exit-code --quiet HEAD -- generation
service mysql start >&2
cd generation
java -jar bin/vig-1.8.1.jar --res=resources --scale="$2" >/dev/null
cd resources/csvs
bash -e clean.sh >&2
bash -e headers.sh >&2
"""


class Product(StrEnum):
    """Fixed outputs permitted from the publisher image."""

    CSV = "csv"
    SQL = "sql"
    MIXED = "mixed"
    DISTRIBUTION = "distribution"


def generate(
    path: Path,
    scale: int,
    product: Product = Product.CSV,
    *,
    profile: str = "csv",
) -> None:
    """Check scratch headroom and run the publisher's Java and cleanup steps."""
    if scale not in (1, 10, 100):
        raise ValueError("Unsupported GTFS scale")
    stats = os.statvfs(path.parent)
    if stats.f_bavail * stats.f_frsize < (512 + 20 * scale) << 20:
        raise RuntimeError("Insufficient GTFS scratch")
    suffix = "tar -cf - -- *.csv"
    if product == Product.DISTRIBUTION:
        suffix = distribution_script(scale, profile)
    elif product != Product.CSV:
        if scale != 100:
            raise ValueError("Transport projection requires scale 100")
        hashes = "\n".join(
            f"{digest}  {name}.csv" for name, digest in SCALE_100.items()
        )
        suffix = (
            Path(__file__)
            .with_name("transport.sh")
            .read_text()
            .replace("@FROZEN@", hashes)
        )
    command = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--platform=linux/amd64",
        "--entrypoint=/bin/bash",
        IMAGE,
        "-c",
        _GENERATE + suffix,
        "gtfs",
        COMMIT,
        str(scale),
        product.value,
    ]
    with path.open("xb") as output:
        subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=output,
            check=True,
            timeout=1800,
        )


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Capture identities and counts, optionally materializing small scales."""

    tables: Tables
    counts: dict[str, int]
    identities: dict[str, str]


def generated_csv(path: Path) -> tuple[Tables, dict[str, str]]:
    """Materialize the full small-scale input after validating every member."""
    snapshot = inspect_csv(path, retain=True)
    return snapshot.tables, snapshot.identities


def inspect_csv(
    path: Path,
    *,
    retain: bool = False,
    shape_sink: Callable[[Record], None] | None = None,
) -> Snapshot:
    """Read ten regular CSV members without extracting any filesystem paths."""
    tables: Tables = {}
    counts: dict[str, int] = {}
    identities: dict[str, str] = {}
    aliases = {name + ".csv": name for name in TABLES}
    with TarFile.open(path, "r:") as archive:
        for member in archive:
            name = aliases.get(member.name)
            if (
                name is None
                or name in counts
                or not member.isfile()
                or member.issparse()
                or not 0 < member.size <= 1 << 30
            ):
                raise ValueError("Unexpected Madrid archive member")
            handle = archive.extractfile(member)
            if handle is None:
                raise ValueError("No GTFS data")
            with handle:
                digest = hashlib.sha256()
                while chunk := handle.read(1 << 20):
                    digest.update(chunk)
                identities[name] = digest.hexdigest()
                handle.seek(0)
                with io.TextIOWrapper(
                    handle, encoding="utf-8-sig", newline=""
                ) as stream:
                    reader = csv.reader(stream, strict=True)
                    headers = next(reader, None)
                    if (
                        not headers
                        or len(headers) != len(set(headers))
                        or not all(headers)
                    ):
                        raise ValueError("Invalid column names")
                    rows: list[Record] = []
                    count = 0
                    for fields in reader:
                        if len(fields) != len(headers):
                            raise ValueError(
                                f"Incorrect width for {name} row {reader.line_num}"
                            )
                        count += 1
                        if retain:
                            row = {
                                k: v or None
                                for k, v in zip(headers, fields, strict=True)
                            }
                            if name == "SHAPES" and shape_sink is not None:
                                shape_sink(row)
                            else:
                                rows.append(row)
                    if not count:
                        raise ValueError(f"Empty {name}")
                    counts[name] = count
                    if retain:
                        tables[name] = rows
    if counts.keys() != set(TABLES):
        raise ValueError("Missing GTFS tables")
    return Snapshot(tables, counts, identities)


def verify_counts(scale: int, counts: dict[str, int]) -> None:
    """Reject partial generation against the publisher's observed base counts."""
    base = {
        "AGENCY": 1,
        "CALENDAR": 5,
        "CALENDAR_DATES": 70,
        "FEED_INFO": 1,
        "FREQUENCIES": 855,
        "ROUTES": 13,
        "SHAPES": 58_540,
        "STOPS": 1_262,
        "STOP_TIMES": 2_364,
        "TRIPS": 130,
    }
    if scale not in (1, 10, 100) or counts != {
        k: n * scale for k, n in base.items()
    }:
        raise ValueError(f"Unexpected generated cardinalities for GTFS-{scale}")


SCALE_ONE = {
    "AGENCY": "8bcac59e089605e25f6ee266117d3081871fd1480d29a8a4b5a2563cc5475aac",
    "CALENDAR": "97f63bff3544625cd5490ff77136c6dc5e2bf86a581946162e26030241977e48",
    "CALENDAR_DATES": "c8fee1d49bea33214de42247f0f1d2ed7981ad27b7b0c00bd601d59e4cdf3a42",
    "FEED_INFO": "c59e465665523d09c9ccb8b354d43f916c46b2b80b4e06ef6979d8acc00a804e",
    "FREQUENCIES": "80df272dad311d2ceb99a656c73ca085029759d4ad391ac5480d961312deb210",
    "ROUTES": "e397b038227c7987cf2dee82770a79b59e986e31b110948b6dfef8a9cbe86677",
    "SHAPES": "8e64080c5f5f5e8eaaf2c847100fada8654f1a472a0d76437e92e0375ce2803b",
    "STOPS": "62d73fe9012ec550bdad37d4f7fa93141c81a32932631c4a34c0019b6229c5c8",
    "STOP_TIMES": "eaf42b421ffdaa053caf02ff8add7723cc33094a231ed629e001b141f9335aea",
    "TRIPS": "a111a26caffc51c816dbf162e8a3385aa54f6000144569491cc1f13936a11c6a",
}


SCALE_10 = {
    "AGENCY": "c606a97b0e3d99319452b5c00d16b93b14d6b5ef1cdef110f3c659a17eb74f20",
    "CALENDAR": "1209ae38be53ec174a31459fb70dbb72634f0f702c2318c945cf53e3dc61aa87",
    "CALENDAR_DATES": "9821be3f9e4696d8df039d4ebec5d5ff9c83b145630be149c5136cdc54f526c7",
    "FEED_INFO": "5bbb1cb980121dbeb10be94b9c012a975a2f5bdf713f224977928ae759f0df9c",
    "FREQUENCIES": "549800ad6861afacdf5855f2f69709be5ff31547c4c1bac2dc0d71142fb26aad",
    "ROUTES": "ec71bcd80f227622456e0a2358069870858abdd7d90a80c25e34b8d4f6d7f341",
    "SHAPES": "d887de81b50488e597291c62805e458e607b55208e14664cec81e3af11aa0ef1",
    "STOPS": "d1da50ac3f4c91944dd933616f0b6607b58335473ff99462786f0ea4f5e637df",
    "STOP_TIMES": "88aa2aed7153a44ab0f00e3950170c6cf521b886e327a35b5d25577da0cbbdbc",
    "TRIPS": "9f505dc3bcc1dc6694db1f95dc2d2d323e2b805658d4a51ce1463ce472ac69d6",
}

SCALE_100 = {
    "AGENCY": "1493cb6e1db7e24ae936dd57a61039167914fe32f7798b4fbdc296da749249ee",
    "CALENDAR": "b876ee82e151982b2ee0ac4b77e79a7f15b1ff4604adbc7108636cb31a528e23",
    "CALENDAR_DATES": "93a340f86a89dd1a86937ce25c759b92cad1cb535dd86c358c1b583768d4f184",
    "FEED_INFO": "afc52eb25326e9415182bea4278558b19aa3145d2059fc13a365e0b219fd121e",
    "FREQUENCIES": "b3739713c9d3181d09922f2de2d31fec748524f6b793f0ff3a7e927e293ed69f",
    "ROUTES": "53acfe56583dab3d6f677850e5ccc5fa677d17117d8a87d0ff2b2f27496dbd29",
    "SHAPES": "b2ee0c0f232b09fed34a64524d5f843ee1a1d6ed88f30cf08c98bf47688932f7",
    "STOPS": "a6bae206e4874dfa32ddb3b8eef6d6fc9964807ea595ec311ba63caaf61b3a30",
    "STOP_TIMES": "724417ca44a62885e99d280c0a3a1a2bd901302deeca86f27266793948b836bc",
    "TRIPS": "888c97e5543258be35b2e1488a8da0331e687c1abec065a7582c475b2cd8e0a3",
}


def verify_identity(scale: int, identities: dict[str, str]) -> None:
    """Require the exact generated files from the first observed releases."""
    expected = {1: SCALE_ONE, 10: SCALE_10, 100: SCALE_100}
    if scale not in expected or identities != expected[scale]:
        raise ValueError(
            f"GTFS-{scale} differs from the frozen publisher sample"
        )


def layout(profile: str) -> dict[str, str]:
    """Resolve explicit file/SQL profiles, never claiming an active Mongo source."""
    if profile in ("csv", "json", "xml", "sql"):
        return dict.fromkeys(TABLES, profile)
    for offset, assignment in enumerate(profiles()[-5:]):
        if profile == f"rotation_{offset}":
            sources = ("json" if fmt == "mongo" else fmt for fmt in assignment)
            return dict(zip(TABLES, sources, strict=True))
    raise ValueError("Unknown format profile")


def distribution_script(scale: int, profile: str) -> str:
    """Fill a fixed publisher conversion script only with validated assignments."""
    if scale not in (1, 10, 100):
        raise ValueError("Unexpected distribution scale")
    hashes = {1: SCALE_ONE, 10: SCALE_10, 100: SCALE_100}[scale]
    check = "\n".join(
        f"{digest}  {name}.csv" for name, digest in hashes.items()
    )
    assignment = " ".join(
        f"{name}:{fmt}" for name, fmt in layout(profile).items()
    )
    template = Path(__file__).with_name("distribution.sh").read_text()
    return template.replace("@FROZEN@", check).replace(
        "@ASSIGNMENT@", assignment
    )
