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

from tests.e2e.law_document.render_exchange import exchange


def render(
    root: Path,
    compiler: Path,
    worker: Path,
    bundle: Path,
    marker: Path,
    *,
    pleading: dict[str, str] | None = None,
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
    key = "dossier.json" if pleading is None else "pleadings.json"
    (template,) = (
        item
        for item in PluginRegistry.discover().document_templates()
        if item["key"] == key
        and item["plugin_id"] == "recours_contentieux_administratif"
    )
    result = subprocess.run(
        [str(binary)],
        cwd=root,
        user=1000 if os.getuid() == 0 else None,
        group=1000 if os.getuid() == 0 else None,
        extra_groups=() if os.getuid() == 0 else None,
        input=json.dumps([template, pleading]).encode(),
        capture_output=True,
        check=False,
        timeout=100,
    )
    if result.returncode or not result.stdout.startswith(b"%PDF-"):
        raise RuntimeError("The isolated document compilation failed")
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


def compile_pleading(variables: dict[str, str], output: Path) -> None:
    """Compile the reviewed public fields and inspect each rendered page offline."""
    if not variables.get("exhibits") or any(
        key.startswith("vault_") for key in variables
    ):
        raise ValueError("Invalid public variables")
    if spool := os.environ.get("GALADRIL_RENDER_DIR"):
        inspect_pleading(exchange(Path(spool), variables), output, variables)
        return
    resources = (
        Path(__file__)
        .absolute()
        .with_name("compiler_paths.txt")
        .read_text()
        .split()
    )
    with tempfile.TemporaryDirectory(
        dir=os.environ.get("TEST_TMPDIR")
    ) as directory:
        content = render(
            Path(directory),
            *(Path(path).resolve() for path in resources),
            pleading=variables,
        )
    inspect_pleading(content, output, variables)


def inspect_pleading(
    content: bytes, output: Path, variables: dict[str, str]
) -> None:
    """Verify page numbers and a detached inventory on either compilation path."""
    document = pdfium.PdfDocument(content)
    try:
        if len(document) < 2:
            raise ValueError("Missing detached inventory")
        inventories: list[int] = []
        pages: list[str] = []
        for index in range(len(document)):
            page = document[index]
            text = page.get_textpage().get_text_range().casefold()
            pages.append(" ".join(text.split()))
            if "bordereau des pièces" in " ".join(text.split()):
                inventories.append(index)
            if f"{index + 1}/{len(document)}" not in "".join(text.split()):
                raise ValueError("Unexpected pagination")
            page.render(scale=1.5).to_pil().save(
                output / f"page-{index + 1:03}.png"
            )
        if len(inventories) != 1 or inventories[0] == 0:
            raise ValueError("Missing or repeated inventory")
        main = " ".join(pages[: inventories[0]])
        facts, discussion, relief = (
            main.find(heading)
            for heading in (
                "rappel des faits et de la procédure",
                "discussion",
                "par ces motifs",
            )
        )
        if (
            not (0 <= facts < discussion < relief)
            or len(main[discussion:relief]) < 40
        ):
            raise ValueError("Missing or unordered pleading sections")
        if "il est demandé au tribunal administratif" not in main[
            relief:
        ] and variables["court"].startswith("Tribunal administratif"):
            raise ValueError("Missing address to the court")
        intro = variables.get("address_intro", "").casefold()
        author = main[:facts].partition("contre")[0]
        if intro and author.count(intro) != 1:
            raise ValueError("Missing address introduction")
        if (
            "sans avocat" in variables.get("quality", "")
            and "sans avocat" not in author
        ):
            raise ValueError("Missing personal appearance")
        city = variables.get("signature_city", "")
        prefix = f"Fait à {city} le" if city else "Le"
        signature = f"{prefix} {variables['document_date']}.".casefold()
        if signature not in main[relief:] or (
            not city and "fait à " in main[relief:]
        ):
            raise ValueError("Unexpected signing place or date")
        if "[moyen]" in variables["body"] and (
            "[moyen]" in main or "1. sur" not in main[discussion:relief]
        ):
            raise ValueError("Missing numbered ground")
        discussion_text = main[discussion:relief]
        for marker, heading in (
            ("[recevabilite]", "sur la recevabilité"),
            ("[externe]", "sur la légalité externe"),
            ("[interne]", "sur la légalité interne"),
            ("[accessoires]", "sur les conclusions accessoires"),
        ):
            if marker in variables["body"].splitlines() and (
                heading not in discussion_text or marker in discussion_text
            ):
                raise ValueError("Missing discussion heading")
        if (
            any(
                not entry.startswith("0|")
                for entry in variables["facts"].split("\n\n")
            )
            and "pièce n" not in main[facts:discussion]
        ):
            raise ValueError("Missing evidence callout")
        with (output / "requete.pdf").open("xb") as stream:
            stream.write(content)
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

    with tempfile.TemporaryDirectory(
        dir=os.environ.get("TEST_TMPDIR")
    ) as directory:
        compile_pleading(
            {
                "court": "Tribunal administratif de test",
                "number": "",
                "procedure": "rep",
                "nature": "requete",
                "brief": "",
                "position": "requerant",
                "quality": "requérante, agissant en son nom propre, sans avocat",
                "address_intro": "demeurant",
                "coparties": "",
                "opponents": "Organisme fictif",
                "contested": "Acte de test",
                "subject": "Annulation de l'acte de test",
                "document_date": "13/12/2026",
                "signature_city": "",
                "facts": "1|2 janvier 2026. Acte de test.\n\n2|3 janvier 2026. Notification.",
                "body": "[recevabilite]\n\nTexte de contrôle.\n\n[interne]\n\n[moyen]Sur la qualification retenue\n\nÉchantillon de vérification typographique.",
                "references": "",
                "relief": "d’annuler cet acte ;\n\nde rejeter le surplus.",
                "exhibits": "1. Acte de test\n\n2. Notification de test",
            },
            Path(directory),
        )
