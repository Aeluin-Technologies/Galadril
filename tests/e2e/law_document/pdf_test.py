"""Render a packaged letter through libSQL and the mandatory native sandbox."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pypdfium2 as pdfium
from galadril_plugin_runtime import PluginRegistry


def render(
    root: Path, compiler: Path, worker: Path, bundle: Path, marker: Path
) -> bytes:
    """Stage only public assets and drop to the dedicated production UID."""
    runtime = root / "runtime"
    runtime.mkdir()
    for folder in ("usr/lib", "lib"):
        source = marker.parent / folder
        if source.exists():
            shutil.copytree(source, runtime / folder)
    shutil.copy2(worker, runtime / "compiler-worker")
    shutil.copy2(bundle, runtime / "bundle.ttb")
    binary = root / "compiler"
    shutil.copy2(compiler, binary)
    if os.getuid() == 0:
        for path in (root, *root.rglob("*")):
            os.chown(path, 1000, 1000)
    elif os.getuid() != 1000:
        raise RuntimeError("The native compiler requires UID 1000")
    (template,) = (
        item
        for item in PluginRegistry.discover().document_templates()
        if item["key"] == "dossier.json"
        and item["plugin_id"] == "recours_contentieux_administratif"
    )
    result = subprocess.run(
        [str(binary)],
        cwd=root,
        user=1000 if os.getuid() == 0 else None,
        group=1000 if os.getuid() == 0 else None,
        extra_groups=() if os.getuid() == 0 else None,
        input=json.dumps(template).encode(),
        capture_output=True,
        check=False,
        timeout=100,
    )
    if result.returncode or not result.stdout.startswith(b"%PDF-"):
        raise RuntimeError("The isolated letter compilation failed")
    return result.stdout


def verify(content: bytes) -> None:
    """Check all public and private markers without logging PDF bytes or text."""
    document = pdfium.PdfDocument(content)
    try:
        if len(document) != 1:
            raise AssertionError("Unexpected page count")
        page = document[0]
        text = page.get_textpage().get_text_range()
        for marker in ("ZORA754", "QUAI827", "GREFFE491", "REQUETE294"):
            if text.count(marker) != 1:
                raise AssertionError("Expected one rendered field per slot")
    finally:
        document.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(
        dir=os.environ.get("TEST_TMPDIR")
    ) as directory:
        verify(
            render(
                Path(directory), *(Path(arg).resolve() for arg in sys.argv[1:])
            )
        )
