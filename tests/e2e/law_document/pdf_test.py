"""Render a packaged letter through libSQL and the mandatory native sandbox."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import pypdfium2 as pdfium
from galadril_plugin_runtime import PluginRegistry

from tests.e2e.law_document.render_exchange import (
    check_authorities,
    check_callouts,
    check_compiled_relief,
    exchange,
    has_inventory,
    without_running_footer,
)


def render(
    root: Path,
    compiler: Path,
    worker: Path,
    bundle: Path,
    marker: Path,
    *,
    pleading: dict[str, str] | None = None,
    profile: bool = False,
    number_paragraphs: bool = False,
    library_copy: bool = False,
    source: str | None = None,
) -> bytes:
    """Stage only public assets and drop to the dedicated production UID."""
    runtime = root / "runtime"
    runtime.mkdir()
    for folder in ("usr/lib", "lib"):
        runtime_files = marker.parent / folder
        if runtime_files.exists():
            shutil.copytree(runtime_files, runtime / folder)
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
    if library_copy:
        if profile or pleading is None:
            raise ValueError("A library copy requires a structured pleading")
        key = "pleadings_copy.json"
    if profile:
        key = "recoursadmin.json"
        if pleading is not None:
            raise ValueError("Profile templates use server bindings")
        pleading = {}
    (template,) = (
        item
        for item in PluginRegistry.discover().document_templates()
        if item["key"] == key
        and item["plugin_id"] == "contentieux_administratif"
    )
    result = subprocess.run(
        [str(binary)],
        env={
            **os.environ,
            "GALADRIL_FIXTURE_NUMBERING": "1" if number_paragraphs else "0",
        },
        cwd=root,
        user=1000 if os.getuid() == 0 else None,
        group=1000 if os.getuid() == 0 else None,
        extra_groups=() if os.getuid() == 0 else None,
        input=json.dumps([template, pleading, source]).encode(),
        capture_output=True,
        check=False,
        timeout=100,
    )
    if result.returncode or not result.stdout.startswith(b"%PDF-"):
        raise RuntimeError("The isolated document compilation failed")
    return result.stdout


def court_copy_text(content: bytes) -> str:
    """Extract the public text of the locally compiled synthetic filing in page order."""
    document = pdfium.PdfDocument(content)
    try:
        return " ".join(
            " ".join(document[index].get_textpage().get_text_range().split())
            for index in range(len(document))
        )
    finally:
        document.close()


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


def compile_pleading(
    variables: dict[str, str],
    output: Path,
    *,
    companion_motion: bool = False,
    companion_letter: bool = False,
) -> None:
    """Compile the reviewed public fields and inspect each rendered page offline."""
    _ = has_inventory(variables)
    if any(key.startswith("vault_") for key in variables):
        raise ValueError("Invalid public variables")
    if spool := os.environ.get("GALADRIL_RENDER_DIR"):
        job = Path(spool)
        if companion_motion or companion_letter:
            if companion_motion == companion_letter or variables["nature"] != (
                "demande-instruction"
                if companion_motion
                else "reponse-mediation"
            ):
                raise ValueError("Unexpected second compilation")
            job = job.with_name(job.name + "-motion")
        inspect_pleading(exchange(job, variables), output, variables)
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
            library_copy=True,
        )
    inspect_pleading(content, output, variables)


def normalized(text: str) -> str:
    """Unify PDF ligatures, superscript glyphs and line breaks."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def inspect_pleading(
    content: bytes, output: Path, variables: dict[str, str]
) -> None:
    """Verify pagination and require a detached inventory exactly when declared."""
    expected = has_inventory(variables)
    document = pdfium.PdfDocument(content)
    try:
        if not len(document) or (expected and len(document) < 2):
            raise ValueError("Missing pleading or detached inventory")
        inventories: list[int] = []
        pages: list[str] = []
        first_page = ""
        for index in range(len(document)):
            page = document[index]
            raw = page.get_textpage().get_text_range()
            if index == 0:
                first_page = raw
            text = normalized(raw)
            _check_public_text(text)
            pages.append(
                normalized(
                    without_running_footer(
                        raw,
                        variables["court"],
                        index + 1,
                        len(document),
                        first_page,
                    )
                )
            )
            if "bordereau des pièces" in text:
                inventories.append(index)
            if f"{index + 1}/{len(document)}" not in "".join(text.split()):
                raise ValueError("Unexpected pagination")
            page.render(scale=1.5).to_pil().save(
                output / f"page-{index + 1:03}.png"
            )
        if expected:
            if len(inventories) != 1 or inventories[0] == 0:
                raise ValueError("Missing or repeated inventory")
            main = " ".join(pages[: inventories[0]])
        elif inventories:
            raise ValueError("Unexpected inventory")
        else:
            main = " ".join(pages)
        inspected = subprocess.run(
            [
                str(Path(__file__).absolute().with_name("inspect_pdf")),
                "destinations",
                "public",
            ],
            input=content,
            timeout=30,
            capture_output=True,
            check=True,
        )
        external: list[tuple[int, str]] = []
        for line in inspected.stdout.decode("ascii").splitlines():
            page_number, _, url = line.partition(" ")
            external.append((int(page_number), url))
        check_authorities(
            variables["facts"] + "\n" + variables["body"],
            external,
            inventories[0] if inventories else len(pages),
        )
        _check_sections(main, variables)
        with (output / "requete.pdf").open("xb") as stream:
            stream.write(content)
    finally:
        document.close()


def _check_letter(main: str, variables: dict[str, str]) -> None:
    """Check that the v3 letter controls frame the text, without a pleading plan."""
    heading, greeting, prose = main.partition("madame, monsieur,")
    body, closing, _ = prose.rpartition("considération respectueuse.")
    if (
        not greeting
        or not closing
        or not body.strip()
        or "objet" not in heading
    ):
        raise ValueError("Missing letter controls")
    if "faits et procédure" in main or "par ces motifs" in main:
        raise ValueError("Unexpected litigation sections")
    if not variables["relief"] and "il est demandé" in body:
        raise ValueError("Unexpected relief for a note")
    check_callouts(variables["facts"] + "\n" + variables["body"], body)
    if (
        variables["nature"] != "note-delibere"
        and not variables["relief"].strip()
    ):
        raise ValueError("Missing motion")
    cursor = 0
    for request in variables["relief"].split("\n\n"):
        if request:
            target = normalized(request)
            index = re.sub(r"(?<=\w)- (?=\w)", "", body).find(target, cursor)
            if index < 0:
                raise ValueError("Missing or unordered request")
            cursor = index + len(target)


def _check_public_text(main: str) -> None:
    if re.search(
        r"sources citées|(?:cetatext|legiarti|juritext)\d|\|\||\[piece:|\[[ap]\d",
        main,
    ):
        raise ValueError("Technical reference leaked into pleading")
    if "note interne — confidentiel" in main:
        raise ValueError("Private review in public document")


def _check_sections(main: str, variables: dict[str, str]) -> None:
    _check_public_text(main)
    if variables["nature"] in {
        "note-delibere",
        "reponse-mediation",
        "demande-instruction",
        "renouvellement-instruction",
    }:
        _check_letter(main, variables)
        return
    facts = main.find("faits et procédure")
    discussion = main.find("discussion")
    relief = _closing(main, variables)
    if (
        not (0 <= facts < discussion < relief)
        or len(main[discussion:relief]) < 40
    ):
        raise ValueError("Missing or unordered pleading sections")
    intro = normalized(variables.get("address_intro", ""))
    author = main[:facts].partition("contre")[0]
    if variables.get("nature") == "requete":
        if intro and author.count(intro) != 1:
            raise ValueError("Missing address introduction")
    elif intro and intro in author:
        raise ValueError("Unexpected address introduction on follow-up")
    if (
        "sans avocat" in variables.get("quality", "")
        and "sans avocat" not in author
    ):
        raise ValueError("Missing personal appearance")
    discussion_text = main[discussion:relief]
    check_callouts(variables["facts"], main[facts:discussion])
    check_callouts(variables["body"], discussion_text)
    if "[moyen]" in variables["body"] and (
        "[moyen]" in main
        or not re.search(r"\b1\s*[o°]\s+sur\b", discussion_text)
    ):
        raise ValueError("Missing numbered ground")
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


def _closing(main: str, variables: dict[str, str]) -> int:
    """Require only the relief actually requested, followed by the signature."""
    city = variables.get("signature_city", "")
    prefix = f"Fait à {city} le" if city else "Le"
    signature = normalized(f"{prefix} {variables['document_date']}.")
    signed = main.rfind(signature)
    if signed < 0 or (
        not city and "fait à " in main[main.find("discussion") :]
    ):
        raise ValueError("Unexpected signing place or date")
    relief = main.find("par ces motifs")
    closing = main[relief:signed]
    if (
        main.count("par ces motifs") != 1
        or closing.count("il est demandé") != 1
    ):
        raise ValueError("Missing or repeated relief formula")
    if variables["procedure"] in {
        "suspension",
        "liberte",
        "mesures-utiles",
        "modification",
        "constat",
        "expertise",
        "provision",
        "conservatoire",
    }:
        if "il est demandé au juge des référés" not in closing:
            raise ValueError("Missing address to the interim judge")
    elif variables["court"].startswith("Tribunal administratif"):
        if "il est demandé au tribunal administratif" not in closing:
            raise ValueError("Missing address to the court")
    _, separator, requests = closing.partition(":")
    if not separator:
        raise ValueError("Missing relief introduction")
    check_compiled_relief(variables["relief"], requests)
    return relief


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
                "body": "[recevabilite]\n\nTexte de contrôle.\n\n[interne]\n\n[moyen]Sur la qualification retenue\n\nÉchantillon de vérification typographique (||P|2|1||). Voir ||N|LEGIARTI000006449326|art. L. 521-1 du CJA||.",
                "references": "LEGIARTI000006449326 (version de contrôle)",
                "relief": "d’annuler cet acte ;\n\nde rejeter le surplus.",
                "exhibits": "1. Acte de test\n\n2. Notification de test",
            },
            Path(directory),
        )
