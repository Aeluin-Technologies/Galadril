"""Public release coordinates for Interactive v1 qualification."""

import re
from dataclasses import dataclass
from math import ceil

DRIVER = "8c6e849a60397eaced9f3cdd08b0efa430366cb9"
IMPLEMENTATION = "11db98cc2ba14c33492f6c0c34e68c8be7e22e5f"
JARS = """
org.apache.commons:commons-collections4:4.0
uk.co.real-logic:sbe:1.0.3-RC2
com.lmax:disruptor:3.3.2
org.hamcrest:hamcrest-all:1.3
com.github.chrisvest:stormpot:2.4
org.hdrhistogram:HdrHistogram:1.2.1
com.google.guava:guava:18.0
commons-cli:commons-cli:1.2
junit:junit:4.12
log4j:log4j:1.2.17
com.fasterxml.jackson.core:jackson-databind:2.13.2
com.fasterxml.jackson.core:jackson-core:2.13.2
com.fasterxml.jackson.core:jackson-annotations:2.13.2
org.apache.commons:commons-math3:3.2
commons-io:commons-io:2.4
org.postgresql:postgresql:42.3.3
com.zaxxer:HikariCP:4.0.3
org.slf4j:slf4j-api:1.7.30
org.slf4j:slf4j-simple:1.7.30
io.zonky.test.postgres:embedded-postgres-binaries-linux-amd64:16.4.0
"""


def artifacts() -> dict[str, str]:
    """Resolve the fixed upstream release set without dynamic dependency resolution."""
    prefix = "https://codeload.github.com/ldbc/ldbc_snb_interactive_v1_"
    urls = {
        "driver.tar.gz": f"{prefix}driver/tar.gz/{DRIVER}",
        "impls.tar.gz": f"{prefix}impls/tar.gz/{IMPLEMENTATION}",
        "jdk.tar.gz": "https://github.com/adoptium/temurin8-binaries/releases/download/jdk8u442-b06/OpenJDK8U-jdk_x64_linux_hotspot_8u442b06.tar.gz",
    }
    for coordinate in JARS.split():
        group, artifact, version = coordinate.split(":")
        filename = f"{artifact}-{version}.jar"
        urls[filename] = (
            f"https://repo.maven.apache.org/maven2/{group.replace('.', '/')}/{artifact}/{version}/{filename}"
        )
    return urls


PINS: dict[str, tuple[int, str]] = {
    "driver.tar.gz": (
        1701187,
        "12259302f2cf0c41dd4b232aa3827ccfb31e3e1106f99ec31ee5f73eb9f5ba96",
    ),
    "impls.tar.gz": (
        4808012,
        "034285587555672371183a230544d98e0a1806225726ebf05656982180c98acf",
    ),
    "jdk.tar.gz": (
        103096556,
        "5b0a0145e7790552a9c8767b4680074c4628ec276e5bb278b61d85cf90facafa",
    ),
    "commons-collections4-4.0.jar": (
        610259,
        "93f8dfcd20831a28d092427723f696bceb70b28e7fb89d7914f14d5ea492ce5a",
    ),
    "sbe-1.0.3-RC2.jar": (
        171372,
        "9ecf6e3cf089aa774e52d15f3f8d0638673ea651ce7dff1b1e0cc29ace1551d7",
    ),
    "disruptor-3.3.2.jar": (
        79474,
        "e2341d809501ce71ab01ad9c228737a9fd6bf46eb6e607f63c2329023e8af300",
    ),
    "hamcrest-all-1.3.jar": (
        306578,
        "4877670629ab96f34f5f90ab283125fcd9acb7e683e66319a68be6eb2cca60de",
    ),
    "stormpot-2.4.jar": (
        52278,
        "4464d473d76c614c445fb3e750dd515419d4a6b26d302425afdeda918c24fae9",
    ),
    "HdrHistogram-1.2.1.jar": (
        53513,
        "0a6de70a72c3616fc3d753717d05bd1fe6344957d2f0355052a19a0e39d7668f",
    ),
    "guava-18.0.jar": (
        2256213,
        "d664fbfc03d2e5ce9cab2a44fb01f1d0bf9dfebeccc1a473b1f9ea31f79f6f99",
    ),
    "commons-cli-1.2.jar": (
        41123,
        "e7cd8951956d349b568b7ccfd4f5b2529a8c113e67c32b028f52ffda371259d9",
    ),
    "junit-4.12.jar": (
        314932,
        "59721f0805e223d84b90677887d9ff567dc534d7c502ca903c0c2b17f05c116a",
    ),
    "log4j-1.2.17.jar": (
        489884,
        "1d31696445697720527091754369082a6651bd49781b6005deb94e56753406f9",
    ),
    "jackson-databind-2.13.2.jar": (
        1534715,
        "0d5459b7f18184c4ce8f07264b1b7feced51529e550a098d6f9e2dfe091138ad",
    ),
    "jackson-core-2.13.2.jar": (
        374739,
        "9bfa278ad05179fb68087851caf607652702ca25424bec8358a3716e751405c8",
    ),
    "jackson-annotations-2.13.2.jar": (
        75717,
        "7d3df5aafa2dc61ad1dbad30f411548c0184ed92d94628c63168721f08237cd4",
    ),
    "commons-math3-3.2.jar": (
        1692782,
        "6268a9a0ea3e769fc493a21446664c0ef668e48c93d126791f6f3f757978fee2",
    ),
    "commons-io-2.4.jar": (
        185140,
        "cc6a41dc3eaacc9e440a6bd0d2890b20d36b4ee408fe2d67122f328bb6e01581",
    ),
    "postgresql-42.3.3.jar": (
        1039047,
        "eed0604f512ba44817954de99a07e2a5470aa4bfcb481d4e63a93e0ff0e0aede",
    ),
    "HikariCP-4.0.3.jar": (
        159222,
        "7c024aeff1c1063576d74453513f9de6447d8e624d17f8e27f30a2e97688c6c9",
    ),
    "slf4j-api-1.7.30.jar": (
        41472,
        "cdba07964d1bb40a0761485c6b1e8c2f8fd9eb1d19c53928ac0d7f9510105c57",
    ),
    "slf4j-simple-1.7.30.jar": (
        15239,
        "8b9279cbff6b9f88594efae3cf02039b6995030eec023ed43928748c41670fee",
    ),
    "embedded-postgres-binaries-linux-amd64-16.4.0.jar": (
        14734966,
        "14a5cf546aee7d327a2f5b46be6c571f2f724a2b485c270d46f3e44a1ac3df18",
    ),
}


COMPLEX = frozenset(f"LdbcQuery{i}" for i in range(1, 15))
SHORT = frozenset(
    {
        "LdbcShortQuery1PersonProfile",
        "LdbcShortQuery2PersonPosts",
        "LdbcShortQuery3PersonFriends",
        "LdbcShortQuery4MessageContent",
        "LdbcShortQuery5MessageCreator",
        "LdbcShortQuery6MessageForum",
        "LdbcShortQuery7MessageReplies",
    }
)
UPDATES = frozenset(
    {
        "LdbcUpdate1AddPerson",
        "LdbcUpdate2AddPostLike",
        "LdbcUpdate3AddCommentLike",
        "LdbcUpdate4AddForum",
        "LdbcUpdate5AddForumMembership",
        "LdbcUpdate6AddPost",
        "LdbcUpdate7AddComment",
        "LdbcUpdate8AddFriendship",
    }
)


@dataclass(frozen=True)
class Latency:
    """Nearest-rank quantiles of actual execution, excluding schedule delay."""

    count: int
    returned_rows: int
    p50_ms: int
    p95_ms: int
    maximum_ms: int


@dataclass(frozen=True)
class Summary:
    """Per-operation latency and schedule checks for the measured window."""

    operations: dict[str, Latency]
    late_starts: int
    maximum_delay_ms: int
    observed_window_ms: int
    missing_types: list[str]
    starts_within_target: bool


def workload(lines: list[str], minimum: int) -> Summary:
    """Check mixed execution using the PostgreSQL handler result conventions."""
    header = "operation_type|scheduled_start_time|actual_start_time|execution_duration_MILLISECONDS|result_code|original_start_time"
    if minimum <= 0 or len(lines) <= minimum or lines[0] != header:
        raise ValueError("Incomplete SNB driver log")
    durations: dict[str, list[int]] = {}
    returned_rows: dict[str, int] = {}
    starts: list[int] = []
    ends: list[int] = []
    delays: list[int] = []
    for line in lines[1:]:
        operation, scheduled, actual, duration, code, _ = line.split("|")
        # PostgreSQL list and singleton handlers emit cardinality, update handlers emit zero.
        if operation not in COMPLEX | SHORT | UPDATES or int(duration) < 0:
            raise ValueError("Unexpected SNB operation or duration")
        if int(code) < 0 or (operation in UPDATES and int(code) != 0):
            raise ValueError("Invalid PostgreSQL handler result")
        returned_rows[operation] = returned_rows.get(operation, 0) + int(code)
        starts.append(int(actual))
        delays.append(int(actual) - int(scheduled))
        ends.append(int(actual) + int(duration))
        durations.setdefault(operation, []).append(int(duration))
    if UPDATES.isdisjoint(durations) or COMPLEX.isdisjoint(durations):
        raise ValueError("Missing updates or complex reads")
    latency: dict[str, Latency] = {}
    for operation, times in durations.items():
        times.sort()
        size = len(times)
        latency[operation] = Latency(
            size,
            returned_rows[operation],
            times[ceil(size * 0.5) - 1],
            times[ceil(size * 0.95) - 1],
            times[-1],
        )
    return Summary(
        latency,
        sum(delay >= 1000 for delay in delays),
        max(delays),
        max(ends) - min(starts),
        sorted((COMPLEX | SHORT | UPDATES) - durations.keys()),
        20 * sum(delay >= 1000 for delay in delays) <= len(delays),
    )


def phase_budget(scale: int, phase: str, coverage: bool) -> int:
    """Bound each subprocess independently of the workload's requested count."""
    if phase == "benchmark":
        return 5400 if coverage else 1200
    return 3600 if scale == 10 else 1200


def failure_summary(output: str) -> tuple[str, list[str]]:
    """Only emit predefined failure classes and known operation identifiers."""
    names = COMPLEX | SHORT | UPDATES
    recent = [
        match.group()
        for match in re.finditer(r"\bLdbc\w+\b", output)
        if match.group() in names
    ][-6:]
    for marker, category in (
        ("No space left on device", "scratch_exhausted"),
        ("OutOfMemoryError", "heap_exhausted"),
        ("Validation Result: FAIL", "validation_failure"),
        ("PSQLException", "postgres_failure"),
    ):
        if marker in output:
            return category, recent
    return "driver_failure", recent
