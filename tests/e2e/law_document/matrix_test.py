"""Qualify published templates with synthetic projections on the native worker."""

import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

from tests.e2e.law_document.pdf_test import (
    inspect_pleading,
    normalized,
    render,
    verify,
)

_REQUEST = {
    "court": "Tribunal administratif de test",
    "number": "",
    "procedure": "rep",
    "nature": "requete",
    "brief": "",
    "brief_number": "",
    "position": "requerant",
    "quality": "requérante, agissant en son nom propre, sans avocat",
    "address_intro": "demeurant",
    "coparties": "",
    "opponents": "Organisme fictif, siège EXEMPLE815",
    "opponent_names": "Organisme fictif",
    "coparty_names": "",
    "contested": "DECISION681",
    "subject": "Annulation SUJET523",
    "document_date": "13/12/2026",
    "signature_city": "Ville fictive",
    "facts": "1|Acte de test.\n\n2|Notification.",
    "body": (
        "[recevabilite]\n\nTexte de contrôle.\n\n[interne]\n\n"
        "[moyen]Sur la qualification retenue\n\n"
        r"Texte littéral \input{FICHIER727} #1 & 50% FIN793."
    ),
    "references": "",
    "relief": "d’annuler cet acte ;\n\nde rejeter le surplus.",
    "exhibits": "1. Décision initiale\n\n2. Notification",
}

_MEMOIR = {
    **_REQUEST,
    "nature": "memoire",
    "subject": "Production du croquis SUJET523",
    "number": "2677123",
    "brief": "complementaire",
    "brief_number": "4",
    "coparties": "COPARTIE182\n\nCOPARTIE183",
    "opponents": "ORGANISME167\n\nORGANISME168",
    "opponent_names": "ORGANISME167 et ORGANISME168",
    "coparty_names": "COPARTIE182 et COPARTIE183",
    "exhibits": (
        "1|2026-03-26. Décision initiale\n\n"
        "2|2026-03-26. Notification\n\n3. Croquis"
    ),
}

_INDEXED = r"""
\NatureActe{requete}
\ModeREP
\TitrePDF{Projet public}
\DeclarerNorme{urgence}{L.~521-1}{code de justice administrative}[LEGIARTI000006449326]
\DeclarerPiece{1}{Décision}
\begin{document}
\EnteteDocument
\Sommaire
\Faits
Examen de la décision.\CitationPiece{1}
\Discussion
\Recevabilite
\Norme{urgence}.
\ParCesMotifs[La partie sollicite : ]
\begin{conclusions}
\item l'annulation de la décision.
\end{conclusions}
\SignatureActe
\BordereauPieces
\end{document}
"""

_INVENTORY = r"""
\NatureActe{bordereau}
\DeclarerPiece{1}{Décision}[26/03/2026]
\DeclarerPiece{2}{Notification}[27/03/2026]
\begin{document}
\BordereauPieces
\end{document}
"""

_LEGACY = r"""
\NatureActe{memoire}
\TypeMemoire{replique}
\begin{document}
\EnteteDocument
\TitrePartie{Discussion}
Le rejet doit être écarté.
\ParCesMotifs
\ConclusionsGOL{d’annuler cet acte.}
\SignatureActe
\end{document}
"""


@dataclass(frozen=True)
class Trial:
    """A synthetic submission through one of the three catalog contracts."""

    name: str
    slot: str = "claimant"
    fields: dict[str, str] | None = None
    source: str | None = None
    markers: tuple[str, ...] = ()

    @property
    def profile(self) -> bool:
        return self.fields is None and self.name != "letter"


def trials() -> tuple[Trial, ...]:
    """Exercise literal GOL data separately from user-authored draft fragments."""
    return (
        Trial("letter", "none"),
        Trial("default_layout", fields=_REQUEST),
        Trial(
            "rep",
            fields={
                **_REQUEST,
                "body": _REQUEST["body"].replace(
                    "Texte de contrôle.",
                    "Texte de contrôle (||I|1|2||) puis la suite (||P|1|-|| ; ||P|2|6||).||D|2|-||",
                ),
            },
        ),
        *(
            Trial(
                procedure,
                fields={**_REQUEST, "procedure": procedure, "court": court},
                markers=(title, addressee),
            )
            for procedure, court, title, addressee in (
                (
                    "appel",
                    "Cour administrative d'appel de test",
                    "Requête d’appel",
                    "à la cour administrative",
                ),
                (
                    "cassation",
                    "Conseil d'État",
                    "Pourvoi en cassation",
                    "au Conseil d’État",
                ),
                (
                    "plein-contentieux",
                    "Tribunal administratif de test",
                    "Requête de plein contentieux",
                    "au tribunal administratif",
                ),
            )
        ),
        Trial(
            "interim",
            fields={
                **_REQUEST,
                "procedure": "suspension",
                "relief": "de suspendre la décision.",
            },
            markers=("référé-suspension", "au juge des référés"),
        ),
        Trial(
            "reply_without_new_evidence",
            fields={
                **_MEMOIR,
                "brief": "replique",
                "subject": "Observations sur les nouvelles pièces SUJET523",
                "brief_number": "",
                "facts": "0|La défense a été communiquée.",
                "exhibits": "",
                "relief": "d’annuler la décision.",
            },
            markers=("Mémoire en réplique",),
        ),
        Trial(
            "numbered",
            fields=_MEMOIR,
            markers=(
                "COPARTIE182",
                "COPARTIE183",
                "ORGANISME167",
                "ORGANISME168",
            ),
        ),
        *(
            Trial(
                kind,
                "respondent",
                {
                    **_MEMOIR,
                    "position": "defendeur",
                    "coparties": "COPARTIE182. COPARTIE183",
                    "opponents": "ORGANISME167. ORGANISME168",
                    "quality": "défenderesse",
                    "brief": kind,
                    "subject": "Réponse au grief de procédure SUJET523",
                    "brief_number": "",
                    "relief": "de rejeter la requête.",
                },
                markers=(title,),
            )
            for kind, title in (
                ("defense", "Mémoire en défense"),
                ("duplique", "Mémoire en duplique"),
            )
        ),
        *(
            Trial(
                name,
                slot="sender",
                fields={
                    **_MEMOIR,
                    "nature": nature,
                    "subject": purpose,
                    "relief": ""
                    if name == "note"
                    else "Je sollicite une production.\n\nJe sollicite un délai.",
                    "brief": "",
                    "brief_number": "",
                    "facts": "",
                    "body": (
                        "La décision (||I|1|2||) précise la date."
                        if name != "renewal"
                        else "Le délai initial est expiré."
                    )
                    + "\n\nUne précision demeure utile.",
                    "exhibits": ""
                    if name == "renewal"
                    else "1. Décision initiale",
                    "coparties": "",
                    "opponents": "Organisation fictive",
                    "position": "defendeur"
                    if name == "renewal"
                    else "requerant",
                },
                markers=(title, "Une précision demeure utile.", to),
            )
            for name, nature, title, purpose, to in (
                (
                    "note",
                    "note-delibere",
                    "Note en délibéré",
                    "Précisions demandées à l’audience SUJET523",
                    "À la présidence de la formation de jugement",
                ),
                (
                    "motion",
                    "demande-instruction",
                    "Demande de mesures d’instruction",
                    "Production du registre SUJET523",
                    "Au greffe",
                ),
                (
                    "renewal",
                    "renouvellement-instruction",
                    "Renouvellement de la demande de mesures d’instruction",
                    "Suites de la demande SUJET523",
                    "Au greffe",
                ),
            )
        ),
        Trial(
            "mediation",
            slot="sender",
            fields={
                **_MEMOIR,
                "nature": "reponse-mediation",
                "subject": "Précisions sur le coût et la durée",
                "brief": "",
                "brief_number": "",
                "facts": "",
                "body": "Vous avez proposé aux parties une médiation.",
                "relief": "Je sollicite une précision sur les frais envisagés.",
                "exhibits": "",
                "coparties": "",
                "opponents": "Organisation fictive",
            },
            markers=(
                "Réponse à la proposition de médiation",
                "Madame, Monsieur,",
                "frais envisagés",
                "considération respectueuse",
            ),
        ),
        Trial("memoir"),
        Trial("petition", source=r"\input{requete}"),
        Trial(
            "mail", "sender", source=r"\input{courrier}", markers=("GREFFE491",)
        ),
        Trial(
            "inventory",
            "none",
            source=_INVENTORY,
            markers=("26/03/2026", "27/03/2026"),
        ),
        Trial("indexed", source=_INDEXED, markers=("La partie sollicite",)),
        Trial("legacy", source=_LEGACY),
    )


def _check_metadata(document: pdfium.PdfDocument, trial: Trial) -> None:
    info = document.get_metadata_dict()
    if not info.get("Title") and trial.name != "letter":
        raise ValueError("Missing document title")
    if trial.name == "indexed" and info["Title"] != "Projet public":
        raise ValueError("Incorrect public title override")
    metadata = " ".join(info.values()).casefold()
    for token in (
        "ZORA754",
        "QUAI827",
        "GREFFE491",
        "ORGANISME167",
        "ADRESSE682",
        "AGENT514",
        "2677123",
        "SUJET523",
        "COPARTIE182",
        "DECISION681",
    ):
        if token.casefold() in metadata:
            raise ValueError("Non-public metadata")
    if document.count_attachments():
        raise ValueError("Embedded attachment")
    titles = [normalized(item.get_title()) for item in document.get_toc()]
    if any("bordereau" in title for title in titles):
        raise ValueError("Unexpected inventory bookmark")
    if trial.name == "indexed" and not all(
        any(section in title for title in titles)
        for section in ("faits et procédure", "discussion", "par ces motifs")
    ):
        raise ValueError("Incomplete PDF outline")


def _check_numbered(pages: list[str]) -> None:
    for page in pages:
        if not re.search(
            r"mémoire complémentaire n[o°] 4 dans l['’]affaire n[o°] 2677123",
            page,
        ):
            raise ValueError("Incorrect numbered brief footer")
    text = " ".join(pages)
    if (
        text.count("produit le 26 mars 2026") != 1
        or "26/03/2026" in text
        or text.count("produit le") != 1
        or "date de production non renseignée" not in text
    ):
        raise ValueError("Production dates were fabricated, lost or repeated")


def _check_text(trial: Trial, pages: list[str]) -> None:
    text = " ".join(pages)
    if "??" in text or any(
        normalized(token) not in text for token in trial.markers
    ):
        raise ValueError("Incomplete or unresolved fixture")
    if trial.fields:
        opening = trial.fields["nature"] == "requete"
        if ("quai827" in text) != opening:
            raise ValueError("Unexpected party address visibility")
        subject = text.partition("faits et procédure")[0].partition("objet")[2]
        purpose = normalized(trial.fields["subject"])
        if (
            not subject.lstrip(" :").startswith(purpose)
            or text.count(purpose) != 1
        ):
            raise ValueError(f"Unexpected synthetic purpose {subject[:110]!r}")
        if trial.slot == "sender":
            if (
                trial.name in ("renewal", "mediation")
                and "bordereau des pièces" in text
            ):
                raise ValueError("Unexpected new inventory")
            return
        if trial.name == "rep" and not re.search(
            r"texte de contrôle \(pièce n\s*[oº°]\s*1\s*:\s*décision initiale \(p\.\s*2\)\) puis la suite",
            text,
        ):
            raise ValueError(
                f"Missing inline reference {text.partition('texte de contrôle')[2][:100]!r}"
            )
        if trial.name == "rep" and not re.search(
            r"puis la suite \(pièce n\s*[oº°]\s*1\s*;\s*pièce n\s*[oº°]\s*2,\s*p\.\s*6\)\.\s*pièce n\s*[oº°]\s*2\s*:\s*notification",
            text,
        ):
            raise ValueError("Missing grouped or displayed reference")
        prose = text.partition("faits et procédure")[2].partition(
            "par ces motifs"
        )[0]
        numbering = re.findall(
            r"\b([1-9]\d*)\.\s*(?:acte de test|notification|la défense a été communiquée|texte de contrôle|texte littéral)",
            prose,
        )
        expected = (
            ["1", "2", "3"]
            if trial.name == "reply_without_new_evidence"
            else ["1", "2", "3", "4"]
        )
        if trial.name == "default_layout":
            expected = []
        caption = re.split(r"\bpour\s*:", text, maxsplit=1)[0]
        if trial.name in {"default_layout", "rep", "defense"}:
            claim, _, respondent = caption.partition("c/ ")
            names = (
                (
                    "organisme167 et organisme168",
                    "zora754 et copartie182 et copartie183",
                )
                if trial.name == "defense"
                else ("zora754", "organisme fictif")
            )
            if (
                names[0] not in claim
                or names[1] not in respondent
                or any(value in caption for value in ("quai827", "exemple815"))
            ):
                raise ValueError(
                    f"Incorrect or overly detailed party caption {caption[:165]!r}"
                )
        if numbering != expected:
            raise ValueError(
                f"Discontinuous paragraphs {numbering!r} in {prose[:225]!r}"
            )
        for index, _ in enumerate(
            trial.fields["relief"].split("\n\n")
            if trial.fields["relief"]
            else (),
            start=1,
        ):
            if not re.search(rf"\b{index}\s*[o°]\s*\)", text):
                raise ValueError("Missing ordinal on a request for relief")
        if not all(token in text for token in ("fichier727", "50%", "fin793")):
            raise ValueError("Literal content was interpreted as TeX")
        if (
            trial.fields["document_date"]
            in text.partition("faits et procédure")[0]
        ):
            raise ValueError("Date exposed in litigation heading")
    if trial.name == "numbered":
        _check_numbered(pages)
    if (
        trial.name in {"inventory", "indexed"}
        and len(re.findall(r"bordereau des pièces\s*:", text)) != 1
    ):
        raise ValueError("Missing or repeated inventory")
    if (
        trial.name in {"legacy", "memoir", "petition"}
        and text.count("il est demandé") != 1
    ):
        raise ValueError("Missing or repeated automatic formula")
    if trial.name == "indexed" and (
        "il est demandé" in text or text.count("la partie sollicite") != 1
    ):
        raise ValueError("Incorrect custom formula")
    if trial.name != "letter":
        for number, page in enumerate(pages, start=1):
            if f"{number}/{len(pages)}" not in "".join(page.split()):
                raise ValueError("Noncontinuous pagination")


def inspect(
    trial: Trial, content: bytes, output: Path, inspector: Path
) -> None:
    """Check page appearance, linked objects, metadata and empty AcroForm slots."""
    navigation = "indexed" if trial.name == "indexed" else "plain"
    subprocess.run(
        [inspector, trial.slot, navigation],
        input=content,
        check=True,
        timeout=15,
    )
    if trial.fields:
        inspect_pleading(content, output, trial.fields)
    elif trial.name == "letter":
        verify(content)
    with pdfium.PdfDocument(content) as document:
        _check_metadata(document, trial)
        pages: list[str] = []
        for index in range(len(document)):
            page = document[index]
            pages.append(normalized(page.get_textpage().get_text_range()))
            if not trial.fields:
                page.render(scale=1.5).to_pil().save(
                    output / f"page-{index + 1:03}.png"
                )
        _check_text(trial, pages)
    if not trial.fields:
        (output / "document.pdf").write_bytes(content)


def main() -> None:
    """Run isolated jobs, retaining only this test's synthetic PDF fixtures."""
    resources = (
        Path(__file__)
        .absolute()
        .with_name("compiler_paths.txt")
        .read_text()
        .split()
    )
    inspector = Path(sys.argv[1]).resolve()
    for trial in trials():
        print(f"Compiling synthetic fixture {trial.name}", flush=True)
        output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / trial.name
        output.mkdir()
        with tempfile.TemporaryDirectory(
            dir=os.environ.get("TEST_TMPDIR")
        ) as directory:
            content = render(
                Path(directory),
                *(Path(path).resolve() for path in resources),
                pleading=trial.fields,
                profile=trial.profile,
                number_paragraphs=trial.fields is not None
                and trial.name != "default_layout",
                source=trial.source,
            )
        inspect(trial, content, output, inspector)


if __name__ == "__main__":
    main()
