"""Install only verified LDBC source, JVM, dependencies and PostgreSQL on scratch."""

import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

from eskg.download import fetch
from eskg.snb.interactive.inputs import PINS, artifacts


def install(root: Path) -> Path:
    """Stage pinned releases, compile upstream sources and return the JDK home."""
    jars = root / "jars"
    jars.mkdir()
    for name, url in artifacts().items():
        size, digest = PINS[name]
        file = jars / name
        fetch(url, file, max_bytes=size, size=size, sha256=digest)
        if name.startswith("embedded-postgres-"):
            with zipfile.ZipFile(file) as jar:
                (member,) = [
                    entry for entry in jar.namelist() if entry.endswith(".txz")
                ]
                with (
                    jar.open(member) as stream,
                    tarfile.open(fileobj=stream, mode="r|xz") as data,
                ):
                    data.extractall(root / "pg", filter="data")
            file.unlink()
        elif name.endswith(".tar.gz"):
            with tarfile.open(file) as data:
                dest = root / name.split(".")[0]
                data.extractall(dest, filter="data")
            file.unlink()
    print(
        json.dumps({"phase": "verified-software", "artifacts": len(PINS)}),
        flush=True,
    )
    (jdk,) = (root / "jdk").iterdir()
    for directory in ("impls", "driver"):
        (unpacked,) = (root / directory).iterdir()
        unpacked.rename(root / (directory + "-src"))
    classes = root / "classes"
    classes.mkdir()
    source_dirs = [
        root / "driver-src",
        root / "impls-src/common",
        root / "impls-src/postgres",
    ]
    sources = root / "sources.txt"
    sources.write_text(
        "\n".join(
            str(p)
            for base in source_dirs
            for p in sorted((base / "src/main/java").rglob("*.java"))
        )
    )
    for base in source_dirs:
        resources = base / "src/main/resources"
        if resources.is_dir():
            shutil.copytree(resources, classes, dirs_exist_ok=True)
    subprocess.run(
        [
            jdk / "bin/javac",
            "-J-Xmx1g",
            "-proc:none",
            "-encoding",
            "UTF-8",
            "-cp",
            jars / "*",
            "-d",
            classes,
            "@" + str(sources),
        ],
        check=True,
        timeout=180,
        cwd=root,
        env={"HOME": str(root), "PATH": os.defpath},
    )
    print(
        json.dumps(
            {
                "phase": "compiled",
                "sources": len(sources.read_text().splitlines()),
            }
        ),
        flush=True,
    )
    return jdk
