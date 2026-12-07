"""Exercise the exact OCI proposal package under a separate test daemon."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Protocol
from uuid import uuid4

import pytest
from pydantic import BaseModel, Field, JsonValue, TypeAdapter

Digest = Annotated[str, Field(pattern=r"^sha256:[a-f0-9]{64}$")]
_JSON = TypeAdapter(dict[str, JsonValue])
_STRINGS = TypeAdapter(list[str])
_IMAGE_TAG = "local/galadril-proposal:qualification"
_UID = "65532:65532"


class Descriptor(BaseModel):
    digest: Digest
    size: int = Field(ge=0, strict=True)


class Index(BaseModel):
    manifests: tuple[Descriptor]


class Manifest(BaseModel):
    config: Descriptor
    layers: tuple[Descriptor, ...]


class RootFilesystem(BaseModel):
    diff_ids: list[Digest]


class ImageSettings(BaseModel):
    Env: tuple[str, ...] = ()


class Configuration(BaseModel):
    config: ImageSettings
    rootfs: RootFilesystem


@dataclass(frozen=True, slots=True)
class VerifiedImage:
    manifest: str
    config: str
    environment: tuple[str, ...]


def _blob(layout: Path, descriptor: Descriptor) -> Path:
    path = (
        layout / "blobs" / "sha256" / descriptor.digest.removeprefix("sha256:")
    )
    if path.stat().st_size != descriptor.size:
        raise ValueError("OCI blob size differs from the descriptor")
    with path.open("rb") as source:
        content_hash = hashlib.file_digest(source, "sha256").hexdigest()
    if f"sha256:{content_hash}" != descriptor.digest:
        raise ValueError("OCI blob digest differs from the descriptor")
    return path


def _verify(layout: Path, expected: str) -> tuple[VerifiedImage, Configuration]:
    (entry,) = Index.model_validate_json(
        (layout / "index.json").read_bytes()
    ).manifests
    if entry.digest != expected:
        raise ValueError("OCI manifest differs from the approved digest")
    manifest = Manifest.model_validate_json(_blob(layout, entry).read_bytes())
    configuration = Configuration.model_validate_json(
        _blob(layout, manifest.config).read_bytes()
    )
    for layer in manifest.layers:
        _blob(layout, layer)
    return VerifiedImage(
        entry.digest, manifest.config.digest, configuration.config.Env
    ), configuration


def _run(*command: str, stdin: str | None = None, timeout: float = 25.0) -> str:
    return subprocess.run(
        command,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    ).stdout


@pytest.fixture(scope="module")
def image() -> VerifiedImage:
    root = (
        Path(os.environ["TEST_SRCDIR"])
        / os.environ["TEST_WORKSPACE"]
        / "plugins"
    )
    layout = root / "proposal_linux"
    (expected,) = Index.model_validate_json(
        (layout / "index.json").read_bytes()
    ).manifests
    with pytest.raises(ValueError, match="approved digest"):
        _verify(layout, "sha256:" + "0" * 64)
    verified, config = _verify(layout, expected.digest)

    _run("/bin/bash", str(root / "load_proposal_linux.sh"), timeout=120)
    assert (
        _run(
            "docker", "image", "inspect", "--format", "{{.Id}}", _IMAGE_TAG
        ).strip()
        == verified.config
    )
    layers = _run(
        "docker",
        "image",
        "inspect",
        "--format",
        "{{json .RootFS.Layers}}",
        verified.config,
    )
    assert _STRINGS.validate_json(layers) == config.rootfs.diff_ids
    names = {key.partition("=")[0] for key in verified.environment}
    if not names.issubset(
        {
            "PATH",
            "PYTHONPATH",
            "PYTHONDONTWRITEBYTECODE",
            "PYTHONUNBUFFERED",
            "LANG",
            "LC_ALL",
            "SSL_CERT_FILE",
        }
    ):
        pytest.fail("Unexpected baked proposal environment", pytrace=False)
    return verified


def _container(
    image: VerifiedImage,
    arguments: tuple[str, ...],
    *,
    entrypoint: str = "/app",
    name: str,
    allowlist: str = "utils",
) -> str:
    """Create a confined container and retain its stable cleanup identity."""
    identifier = _run(
        "docker",
        "create",
        "--pull=never",
        "--name",
        name,
        "--interactive",
        "--network",
        "none",
        "--read-only",
        "--ipc",
        "none",
        "--user",
        _UID,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        "256m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "32",
        "--env",
        f"GALADRIL_PLUGIN_ALLOWLIST={allowlist}",
        "--entrypoint",
        entrypoint,
        image.config,
        *arguments,
    ).strip()
    assert len(identifier) == 64 and all(
        char in "0123456789abcdef" for char in identifier
    )
    return identifier


def _remove(identifier: str) -> None:
    _run("docker", "container", "rm", "--force", identifier)
    removed = subprocess.run(
        ("docker", "container", "inspect", identifier),
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert removed.returncode != 0 and b"No such container" in removed.stderr


class Isolated(Protocol):
    def __call__(
        self,
        arguments: tuple[str, ...],
        *,
        entrypoint: str = "/app",
        allowlist: str = "utils",
    ) -> str: ...


@pytest.fixture
def isolated(image: VerifiedImage) -> Iterator[Isolated]:
    identifiers: list[str] = []

    def allocate(
        arguments: tuple[str, ...],
        *,
        entrypoint: str = "/app",
        allowlist: str = "utils",
    ) -> str:
        identifier = _container(
            image,
            arguments,
            entrypoint=entrypoint,
            name="galadril-proposal-" + uuid4().hex,
            allowlist=allowlist,
        )
        identifiers.append(identifier)
        assert (
            _run(
                "docker",
                "container",
                "inspect",
                "--format",
                "{{.HostConfig.NetworkMode}}/{{.HostConfig.ReadonlyRootfs}}/{{len .Mounts}}/{{.Image}}",
                identifier,
            ).strip()
            == f"none/true/0/{image.config}"
        )
        environment = _run(
            "docker",
            "container",
            "inspect",
            "--format",
            "{{json .Config.Env}}",
            identifier,
        )
        expected = {
            *image.environment,
            f"GALADRIL_PLUGIN_ALLOWLIST={allowlist}",
        }
        try:
            same_environment = (
                set(_STRINGS.validate_json(environment)) == expected
            )
        except ValueError:
            same_environment = False
        if not same_environment:
            pytest.fail(
                "Unexpected proposal container environment", pytrace=False
            )
        return identifier

    try:
        yield allocate
    finally:
        for identifier in identifiers:
            _remove(identifier)


def _run_peer(identifier: str, *, stdin: str | None = None) -> str:
    output = _run(
        "docker",
        "container",
        "start",
        "--attach",
        "--interactive",
        identifier,
        stdin=stdin,
    )
    assert _run("docker", "container", "wait", identifier).strip() == "0"
    return output


def _frame(index: int, operation: dict[str, JsonValue]) -> str:
    return (
        json.dumps({"version": 1, "id": index, "operation": operation}) + "\n"
    )


_PROBE = """
import errno
import json
import os
from pathlib import Path
import socket

interfaces = {name for _, name in socket.if_nameindex()}
assert interfaces == {'lo'}
try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
        peer.connect(('198.51.100.1', 9))
except OSError as error:
    assert error.errno in {errno.ENETUNREACH, errno.EHOSTUNREACH}
else:
    raise AssertionError('The proposal process has an external route')
try:
    Path('/site-packages/.proposal-proof').write_text('scope probe')
except OSError as error:
    assert error.errno in {errno.EROFS, errno.EACCES}
else:
    raise AssertionError('The proposal process can write to its root filesystem')
status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
assert int(status['CapEff'].strip(), 16) == 0
assert status['NoNewPrivs'].strip() == '1'
assert os.geteuid() == os.getegid() == 65532
secret_dir = Path('/run/secrets')
assert not secret_dir.exists() or not any(secret_dir.iterdir())
assert not Path('/var/run/docker.sock').exists()
packages = []
for base, dirs, _ in Path('/').walk():
    if base == Path('/'):
        dirs[:] = [name for name in dirs if name not in {'proc', 'sys', 'dev'}]
    if 'galadril_plugins' in dirs:
        packages.append(base / 'galadril_plugins')
assert any((package / 'utils/observations.py').is_file() for package in packages)
assert any((package / 'law/dossier.py').is_file() for package in packages)
private = ('utils/service.py', 'utils/store.py', 'law/tools.py')
assert not any((package / module).exists() for package in packages for module in private)
print(json.dumps({'confined': True}))
"""


def test_proposal_image_refuses_egress_writes_and_infrastructure(
    isolated: Isolated,
) -> None:
    identifier = isolated(
        ("-I", "-c", _PROBE), entrypoint="/usr/bin/python3.13"
    )
    try:
        output = _run_peer(identifier)
    except subprocess.CalledProcessError as error:
        stderr: object = getattr(error, "stderr", None)
        detail = stderr[:2048] if isinstance(stderr, str) else "No diagnostic"
        pytest.fail(f"Confinement probe failed: {detail}", pytrace=False)
    assert _JSON.validate_json(output) == {"confined": True}


def test_timed_out_container_is_reaped_exactly(isolated: Isolated) -> None:
    identifier = isolated(
        ("-I", "-c", "import time; time.sleep(120)"),
        entrypoint="/usr/bin/python3.13",
    )
    assert (
        _run("docker", "container", "start", identifier).strip() == identifier
    )
    assert (
        _run(
            "docker",
            "container",
            "inspect",
            "--format",
            "{{.State.Running}}",
            identifier,
        ).strip()
        == "true"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        _run("docker", "container", "wait", identifier, timeout=2)


@pytest.mark.parametrize("plugin", ["law", "utils"])
def test_packaged_proposal_requires_exact_binding_and_returns_domain_result(
    image: VerifiedImage, isolated: Isolated, plugin: str
) -> None:
    capability = {
        "law": "law.algorithm.normalize_dossier",
        "utils": "utils.algorithm.observe_mail",
    }[plugin]
    version = {"law": "0.3.0", "utils": "1.0.0"}[plugin]
    publish_digest = "a" * 64
    artifact_digest = image.manifest.removeprefix("sha256:")
    binding: dict[str, JsonValue] = {
        "capability_id": capability,
        "capability_version": version,
        "publication_sha256": publish_digest,
        "artifact_sha256": artifact_digest,
    }
    data: dict[str, JsonValue] = (
        {
            "id": "dossier",
            "parties": [{"id": "target", "name": "  Party  "}],
            "proceedings": [
                {
                    "id": "merits",
                    "court": "Court",
                    "regime": "fond",
                    "defendant_ids": ["target"],
                }
            ],
            "petition": {
                "id": "petition",
                "proceeding_id": "merits",
                "subject": "Test",
                "facts": "Facts",
                "discussion": "Discussion",
                "relief": "Relief",
            },
        }
        if plugin == "law"
        else {
            "metadata": {
                "source_kind": "email",
                "account_id": "a" * 32,
                "email_id": "b" * 32,
                "message_id": "<fixture@example.org>",
                "sender": "Alice@example.org",
                "recipients": ["alice@example.org", "bob@example.org"],
                "date": "Mon, 26 Oct 2026 10:30:00 +0100",
            }
        }
    )
    identifier = isolated(
        (
            "--profile",
            "proposal",
            "--entrypoint",
            "project",
            "--capability-id",
            capability,
            "--capability-version",
            version,
            "--publication-sha256",
            publish_digest,
            "--artifact-sha256",
            artifact_digest,
        ),
        allowlist=plugin,
    )
    invocation: dict[str, JsonValue] = {
        "plugin_binding": binding,
        "data": data,
        "parameters": {},
    }
    execute = {"type": "execute", "worker": "proposal", "entrypoint": "project"}
    operations: list[dict[str, JsonValue]] = [
        {
            "type": "start",
            "worker": "proposal",
            "profile": "proposal",
            "resources": {
                "cpu_millis": 100,
                "memory_bytes": 1024,
                "gpu_millis": 0,
                "vram_bytes": 0,
            },
        },
        {
            **execute,
            "input": {
                **invocation,
                "plugin_binding": {**binding, "artifact_sha256": "0" * 64},
            },
        },
        {**execute, "input": invocation},
        {"type": "destroy", "worker": "proposal"},
    ]
    output = _run_peer(
        identifier,
        stdin="".join(_frame(index, op) for index, op in enumerate(operations)),
    )
    matches = [
        _JSON.validate_json(line)["outcome"] for line in output.splitlines()
    ]
    assert matches[0] == {"type": "ack"}
    assert matches[1] == {"type": "error", "code": "invalid_request"}
    assert matches[3] == {"type": "ack"}
    result = _JSON.validate_python(matches[2])
    assert result["type"] == "result"
    completed = _JSON.validate_python(result["output"])
    assert completed["type"] == "completed"
    payload = _JSON.validate_python(completed["output"])
    projected = _JSON.validate_python(payload["proposal"])
    if plugin == "law":
        assert _JSON.validate_python(projected["law_dossier"])["parties"] == [
            {"id": "target", "name": "Party", "public_postal_address": None}
        ]
    else:
        assert (
            _JSON.validate_python(projected["message"])["timestamp"]
            == "2026-10-26T09:30:00+00:00"
        )
        participants = projected["participants"]
        assert isinstance(participants, list)
        assert _JSON.validate_python(participants[0])["roles"] == [
            "sender",
            "recipient",
        ]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
