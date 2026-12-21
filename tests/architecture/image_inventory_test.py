"""Verify every content-addressed OCI layer, including files hidden by whiteouts."""

import hashlib
import sys
import tarfile
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, Field


class Descriptor(BaseModel):
    """The digest is the only permitted locator inside the OCI layout."""

    digest: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    size: int = Field(ge=0)

    def verify(self, layout: Path) -> Path:
        blob = layout / "blobs" / "sha256" / self.digest.removeprefix("sha256:")
        assert blob.stat().st_size == self.size
        with blob.open("rb") as stream:
            assert (
                "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
                == self.digest
            )
        return blob


class Index(BaseModel):
    manifests: tuple[Descriptor]


class Manifest(BaseModel):
    config: Descriptor
    layers: tuple[Descriptor, ...] = Field(min_length=1)


class Entrypoint(BaseModel):
    """Security-sensitive OCI runtime settings."""

    user: str = Field(alias="User")
    command: tuple[str, ...] = Field(alias="Entrypoint")


class Runtime(BaseModel):
    """Check that the advertised CPU matches the actual workload."""

    architecture: str
    config: Entrypoint

    def bronze(self, profile: str, machine: str) -> set[str]:
        """Return the executables required for this image."""
        assert self.architecture == machine
        assert self.config.user == "65532:65532"
        scratch = "-Djava.io.tmpdir=/run/intake-runtime"
        launch = {
            "jvm": (
                "/jdk/bin/java",
                scratch,
                "-jar",
                "/quarkus-app/quarkus-run.jar",
            ),
            "native": ("/intake_native", scratch),
        }[profile]
        assert self.config.command == launch
        return {launch[0][1:], "intake-bindings"}


def inspect_image(layout: Path, expected: str) -> None:
    """Check core absence and positive controls on the independently built plugins."""
    (entry,) = Index.model_validate_json(
        (layout / "index.json").read_bytes()
    ).manifests
    manifest = Manifest.model_validate_json(entry.verify(layout).read_bytes())
    config = manifest.config.verify(layout)
    required: set[str] = set()
    bronze = expected.startswith("bronze-")
    machine = ""
    if bronze:
        _, profile, machine = expected.split("-")
        runtime = Runtime.model_validate_json(config.read_bytes())
        required = runtime.bronze(profile, machine)
        expected = "core"
    found: set[str] = set()
    studio = expected == "studio"
    plugin = expected.removesuffix("_proposal")
    dependency: set[str] = set()
    administrative = plugin == "recours_contentieux_administratif"
    chunks = 0
    for layer in manifest.layers:
        with tarfile.open(layer.verify(layout), mode="r|*") as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                if bronze:
                    assert str(path) != "intake"
                    if str(path) in required:
                        assert member.isfile() and member.mode & 0o111
                        binary = archive.extractfile(member)
                        assert binary is not None
                        with binary:
                            elf = binary.read(20)
                        assert elf[:6] == b"\x7fELF\x02\x01"
                        assert (
                            int.from_bytes(elf[18:20], "little")
                            == {
                                "amd64": 62,
                                "arm64": 183,
                            }[machine]
                        ), path
                        required.remove(str(path))
                if (
                    studio
                    and member.isfile()
                    and path.suffix in {".js", ".mjs", ".cjs"}
                    and ".output" in path.parts
                ):
                    stream = archive.extractfile(member)
                    assert stream is not None
                    with stream:
                        chunk = stream.read()
                        for marker in (
                            b"imap_host",
                            b"utils.input.email",
                            b"utils.skill.email",
                            b"law.mcp.research",
                            b"recours_contentieux_administratif",
                            b"contentieux_judiciaire",
                            b"settings_update_servers",
                            b"settings_account_grants",
                            b"settings_reveal_login",
                            b"oauth_start",
                            b"oauth_finish",
                            b"validate_servers",
                        ):
                            assert marker not in chunk, (path, marker)
                    if "_nuxt" in path.parts:
                        chunks += 1
                if "galadril_plugins" in path.parts:
                    suffix = path.parts[
                        path.parts.index("galadril_plugins") + 1 :
                    ]
                    if not suffix:
                        continue
                    if administrative and suffix[0] == "law":
                        if member.isfile():
                            dependency.add("/".join(suffix[1:]))
                        continue
                    assert (
                        expected not in {"core", "studio"}
                        and suffix[0] == plugin
                    ), path
                    if member.isfile():
                        found.add("/".join(suffix[1:]))
                elif expected in {"core", "studio"}:
                    assert path.name not in {
                        "email.avsc",
                        "recoursadmin.cls",
                        "piste_api.py",
                        "librejustice.py",
                        "mail.gol",
                        "delivery.gol",
                    }, path
    assert not required, required
    if studio:
        assert chunks > 0
    elif expected.endswith("_proposal"):
        permitted = {
            "__init__.py",
            "plugin.json",
            "pipelines/__init__.py",
        }
        if administrative:
            assert dependency == {"__init__.py", "plugin.json"}, dependency
            permitted.update(
                {
                    "litigation/__init__.py",
                    "litigation/dossier.py",
                    "litigation/evidence.py",
                    "pipelines/evidence.py",
                }
            )
        else:
            permitted.add(
                "pipelines/cases.py"
                if plugin == "law"
                else "pipelines/proposals.py"
            )
        assert found == permitted, found.symmetric_difference(permitted)
    elif expected != "core":
        if administrative:
            assert (
                "plugin.json" in dependency
                and "ontologies/socle.gol" in dependency
            )
            assert not any(
                path.startswith(("latex/", "research/")) for path in dependency
            )
        assert "plugin.json" in found, found
        assert (
            "mcp_provider.py" if administrative else "service.py"
        ) in found, found


if __name__ == "__main__":
    inspect_image(Path("tests/architecture/image-under-test"), sys.argv[1])
