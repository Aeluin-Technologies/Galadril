"""Render verified filing fields as literal LaTeX in the public template."""

from galadril_plugins.recours_contentieux_administratif.litigation.dossier import (
    Brief,
    Dossier,
    Petition,
    Proceeding,
)

_LATEX = str.maketrans(
    {
        "\\": r"\textbackslash{}",
        "{": r"\{",
        "}": r"\}",
        "%": r"\%",
        "$": r"\$",
        "&": r"\&",
        "#": r"\#",
        "_": r"\_",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
        "’": "'",
        "‘": "`",
        "“": "``",
        "”": "''",
        "–": "--",
        "—": "---",
        "\u00a0": "~",
        "\u202f": r"\,",
    }
)
_REGIMES = {
    "fond": "fond",
    "exces_pouvoir": "rep",
    "plein_contentieux": "plein-contentieux",
    "appel": "appel",
    "cassation": "cassation",
    "autre": "autre",
    "refere_suspension": "suspension",
    "refere_liberte": "liberte",
    "refere_mesures_utiles": "mesures-utiles",
    "refere_modification": "modification",
}


def _defendants(
    dossier: Dossier, proceeding: Proceeding, filing: Petition | Brief
) -> list[str]:
    parties = {party.id: party for party in dossier.parties}
    primary, *others = (
        parties[identifier] for identifier in proceeding.defendant_ids
    )
    name = primary.name.translate(_LATEX)
    address = (primary.public_postal_address or "").translate(_LATEX)
    parts = [rf"\DefinirDefendeur{{{name}}}{{}}{{{address}}}{{}}"]
    defense = isinstance(filing, Brief) and filing.kind in {
        "defense",
        "duplique",
    }
    position = "pour" if defense else "contre"
    for other in others:
        name = other.name.translate(_LATEX)
        address = (other.public_postal_address or "").translate(_LATEX)
        parts.append(
            rf"\AjouterPartie{{{position}}}{{{name}}}{{partie défenderesse}}{{{address}}}{{}}"
        )
    return parts


def _inventory(dossier: Dossier, exhibit_ids: tuple[str, ...]) -> list[str]:
    parts: list[str] = []
    cited = set(exhibit_ids)
    previous: int | None = None
    for number, exhibit in enumerate(dossier.exhibits, start=1):
        if exhibit.id not in cited:
            continue
        if previous is not None and number != previous + 1:
            raise ValueError("Select a continuous exhibit inventory")
        previous = number
        parts.append(
            rf"\DeclarerPiece{{{number}}}{{{exhibit.title.translate(_LATEX)}}}"
        )
    return parts


def render_filing(dossier: Dossier, filing_id: str) -> str:
    """Select a verified filing and leave claimant details in the separate input."""
    filing = next(
        (
            item
            for item in (dossier.petition, *dossier.briefs)
            if item.id == filing_id
        ),
        None,
    )
    if filing is None:
        raise ValueError("Unknown litigation filing")
    proceeding = next(
        item for item in dossier.proceedings if item.id == filing.proceeding_id
    )
    court = proceeding.court.translate(_LATEX)
    court_address = (proceeding.court_address or "").translate(_LATEX)
    number = (proceeding.number or "").translate(_LATEX)
    mode = _REGIMES[proceeding.regime]
    parts = [
        r"\documentclass{recoursadmin}",
        r"\GaladrilEnableSignatureFields",
        r"\input{information}",
        rf"\DefinirJuridiction{{{court}}}{{{court}}}{{{court_address}}}",
        rf"\DeclarerDossier{{redaction}}{{{number}}}{{{mode}}}",
        r"\ChoisirDossier{redaction}",
    ]
    if mode == "autre":
        parts.append(r"\QualificationEntete{Contentieux administratif}")
    parts.extend(_defendants(dossier, proceeding, filing))
    if isinstance(filing, Petition):
        parts.extend(
            [
                r"\NatureActe{requete}",
                rf"\ObjetActe{{{filing.subject.translate(_LATEX)}}}",
            ]
        )
        if mode == "autre":
            parts.append(r"\TitreDocumentLibre{Requête}")
        heading = (
            "Rappel des faits et de la procédure"
            if mode == "rep"
            else "Faits et procédure"
        )
        body = [
            rf"\TitrePartie{{{heading}}}",
            filing.facts.translate(_LATEX),
            "",
            r"\TitrePartie{Discussion}",
            filing.discussion.translate(_LATEX),
            "",
            r"\ParCesMotifs",
            filing.relief.translate(_LATEX),
        ]
    else:
        parts.append(r"\NatureActe{memoire}")
        if filing.kind == "autre":
            parts.append(r"\TitreDocumentLibre{Mémoire}")
        else:
            parts.append(rf"\TypeMemoire{{{filing.kind}}}")
        body = [filing.body.translate(_LATEX)]
    if filing.exhibit_ids:
        parts.extend(_inventory(dossier, filing.exhibit_ids))
    parts.extend(
        [r"\begin{document}", r"\EnteteDocument", *body, r"\SignatureActe"]
    )
    if filing.exhibit_ids:
        parts.extend([r"\clearpage", r"\BordereauPieces"])
    parts.append(r"\end{document}")
    return "\n".join(parts) + "\n"
