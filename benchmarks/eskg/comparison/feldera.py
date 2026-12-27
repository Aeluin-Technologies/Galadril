"""Isolated incremental comparison over eight synchronous input frontiers."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from eskg.comparison.corpus import Frame, compare, read, verify_digest
from eskg.comparison.deltas import changes
from pydantic import BaseModel, ConfigDict

IMAGE = "ghcr.io/feldera/pipeline-manager@sha256:d497a684f4c689d4bf38e83456515cfe6720cb6de26bd39e25c0308433631fd3"
PIPE = "/v0/pipelines/paths"


class Failure(BaseModel):
    """Only error identifiers and a fixed diagnostic vocabulary can leave the worker."""

    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    error_code: str = "unknown"
    message: str = ""

    def diagnostic(self) -> str:
        """Omit paths, arbitrary text, addresses and nested error details."""
        code = (
            self.error_code
            if re.fullmatch(r"[a-zA-Z_]{1,72}", self.error_code)
            else "unknown"
        )
        labels = (
            "timeout",
            "timed out",
            "connection refused",
            "deadline",
            "dns",
            "download",
            "binary",
            "checksum",
            "http",
            "runner",
            "startup",
            "permission denied",
            "operation not permitted",
            "no space",
            "not found",
            "no such file",
            "memory",
            "cpu",
            "unsupported",
            "killed",
            "signal",
            "panic",
            "exited",
            "invalid",
            "runtime",
            "failed to start",
            "storage",
            "transport",
            "hostname",
            "address",
        )
        message = self.message[:8192].casefold()
        return (
            code + " " + ",".join(label for label in labels if label in message)
        )


class State(BaseModel):
    """Only public lifecycle state is exported to diagnostics."""

    model_config = ConfigDict(strict=True)
    program_status: str
    deployment_runtime_status: str | None = None
    deployment_resources_status: str | None = None
    deployment_error: Failure | None = None


class Progress(BaseModel):
    """The committed dataflow frontier must cover every submitted record."""

    model_config = ConfigDict(strict=True)
    total_input_records: int
    total_completed_records: int


class Stats(BaseModel):
    """Documented pipeline-wide counters."""

    global_metrics: Progress


class Member(BaseModel):
    """One typed relation member, including grounded recursive supports."""

    model_config = ConfigDict(strict=True, extra="forbid")
    f: int
    kind: int
    pos: int


def docker(*args: str) -> str:
    """Run the worker's Docker client with fixed resource and lifetime limits."""
    return subprocess.run(
        ["docker", *args],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
        timeout=600,
    ).stdout.strip()


@contextmanager
def isolated() -> Generator[httpx.Client]:
    """Start only the pinned release with no external route or host mount."""
    network = "comparison-" + uuid4().hex
    docker("network", "create", "--internal", network)
    try:
        container = docker(
            "run",
            "-d",
            "--network",
            network,
            "-e",
            "CARGO_NET_OFFLINE=true",
            "-e",
            "CARGO_BUILD_JOBS=2",
            IMAGE,
        )
        try:
            ip = IPv4Address(
                docker(
                    "inspect",
                    "-f",
                    "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                    container,
                )
            )
            if not ip.is_private or ip.is_loopback or ip.is_unspecified:
                raise RuntimeError("Unexpected container address")
            with httpx.Client(
                base_url=f"http://{ip}:8080", trust_env=False, timeout=120
            ) as client:
                for _ in range(120):
                    try:
                        if client.get("/v0/pipelines").is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(1)
                else:
                    raise TimeoutError("Pipeline manager unavailable")
                yield client
        finally:
            docker("rm", "-f", container)
    finally:
        docker("network", "rm", network)


def compile_program(client: httpx.Client, sql: str) -> None:
    """Use only the in-image SQL compiler, Cargo.lock and cached packages."""
    response = client.post(
        "/v0/pipelines",
        json={
            "name": "paths",
            "program_code": sql,
            "program_config": {"profile": "optimized"},
            "runtime_config": {"workers": 1},
        },
    )
    response.raise_for_status()
    started = False
    previous = None
    for _ in range(750):
        raw = client.get(PIPE).raise_for_status()
        state = State.model_validate_json(raw.content)
        last = state.program_status
        status = (
            last,
            state.deployment_resources_status,
            state.deployment_runtime_status,
        )
        if status != previous:
            previous = status
            print("Feldera", *status, flush=True)
        if state.deployment_error is not None:
            raise RuntimeError(
                "Feldera deployment " + state.deployment_error.diagnostic()
            )
        if last.endswith("Error"):
            raise RuntimeError("Feldera compiler failure")
        if state.deployment_runtime_status == "Running":
            return
        if not started and last == "Success":
            client.post(PIPE + "/start?initial=running").raise_for_status()
            started = True
        time.sleep(1)
    raise TimeoutError("Feldera compilation or startup timed out")


def submit(
    client: httpx.Client, previous: list[Frame], current: list[Frame]
) -> int:
    """Send no oracle-derived output to the dataflow."""
    batch: list[str] = []
    sent = 0

    def flush() -> None:
        client.post(
            PIPE
            + "/ingress/inputs?format=json&update_format=insert_delete&array=false",
            content="".join(batch).encode("ascii"),
            headers={"Content-Type": "application/json"},
        ).raise_for_status()
        batch.clear()

    for index, frame in enumerate(current):
        old = previous[index] if previous else None
        for action, x, y, sign in changes(old, frame):
            batch.append(
                json.dumps(
                    {action: {"f": index, "x": x, "y": y, "polarity": sign}}
                )
                + "\n"
            )
            sent += 1
            if len(batch) == 5000:
                flush()
    if batch:
        flush()
    return sent


def settle(client: httpx.Client, expected: int) -> None:
    """No other producer is admitted to this fresh pipeline."""
    for _ in range(600):
        response = client.get(PIPE + "/stats").raise_for_status()
        metrics = Stats.model_validate_json(response.content).global_metrics
        if (
            metrics.total_input_records
            == metrics.total_completed_records
            == expected
        ):
            return
        time.sleep(0.1)
    raise TimeoutError("Pipeline failed to settle at expected input count")


def verify(client: httpx.Client, current: list[Frame], step: int) -> None:
    """Ad-hoc SQL reads the materialized incremental result without recomputing it."""
    query = {"sql": "SELECT f,kind,pos FROM witnesses", "format": "json"}
    with client.stream("GET", PIPE + "/query", params=query) as response:
        response.raise_for_status()
        rows = io.StringIO()
        for ordinal, line in enumerate(response.iter_lines(), start=1):
            if ordinal > len(current) * 129 or len(line) > 256:
                raise ValueError("Unexpected Feldera result size")
            member = Member.model_validate_json(line)
            rows.write(f"{member.f}\t{member.kind}\t{member.pos}\n")
        rows.seek(0)
        compare(current, rows, step=step)


def run(binary: Path, program: Path) -> None:
    """Check all independent contexts on the same live incremental circuit."""
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as scratch:
        path = Path(scratch) / "oracle.csv"
        with path.open("xb") as target:
            subprocess.run(
                [binary, "--corpus"], stdout=target, check=True, timeout=1200
            )
        with path.open(encoding="ascii") as source:
            frames = read(source)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    verify_digest(digest)
    print("Feldera", IMAGE, digest, flush=True)
    with isolated() as client:
        compile_program(client, program.read_text(encoding="ascii"))
        previous: list[Frame] = []
        expected = 0
        for step in range(8):
            current = frames[step::8]
            started = time.monotonic_ns()
            sent = submit(client, previous, current)
            expected += sent
            settle(client, expected)
            elapsed = time.monotonic_ns() - started
            verify(client, current, step + 1)
            print(
                json.dumps(
                    {
                        "step": step + 1,
                        "inputs": sent,
                        "matched": len(current),
                        "submit_and_settle_ns": elapsed,
                    }
                ),
                flush=True,
            )
            previous = current


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
