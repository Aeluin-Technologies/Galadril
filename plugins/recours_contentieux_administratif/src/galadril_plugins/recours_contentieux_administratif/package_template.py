"""Build the reviewed catalog resource from the editable LaTeX sources."""

import json
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent
    source = root / "latex"
    assets = [
        {"path": path.name, "data": path.read_text(encoding="utf-8")}
        for path in sorted(source.iterdir())
        if path.is_file() and path.suffix in {".tex", ".cls"}
    ]
    template = {
        "name": "Contentieux administratif — recoursadmin",
        "description": (
            "Projet LaTeX pour mémoire, requête et courrier au greffe. "
            "Choisir l’acte dans draft.tex. Le compilateur renseigne information.tex."
        ),
        "execution_context": "recours_contentieux_administratif.administratif",
        "entrypoint": "main.tex",
        "assets": assets,
        "variables": {
            key: {"kind": "text", "required": required}
            for key, required in (
                ("project_administration_name", True),
                ("project_administration_address", True),
                ("project_administration_representative", True),
                ("project_court_name", True),
                ("project_court_registry_address", True),
                ("project_document_date", True),
                ("project_case_number", False),
                ("project_signature_city", False),
                ("profile_first_name", True),
                ("profile_last_name", True),
                ("profile_address", True),
                ("profile_title", False),
                ("profile_email", False),
                ("profile_capacity", False),
            )
        },
    }
    root.joinpath("recoursadmin.json").write_text(
        json.dumps(template, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    letter = {
        "name": "Courrier au greffe — dossier",
        "description": "Courrier associé à une instance. Le coffre fournit le nom et l’adresse du signataire.",
        "entrypoint": "main.tex",
        "assets": [
            {"path": path.name, "data": path.read_text(encoding="utf-8")}
            for path in sorted(source.joinpath("dossier").glob("*.tex"))
        ],
        "variables": {
            key: {"kind": "text", "required": True}
            for key in (
                "vault_party_name",
                "vault_party_address",
                "court",
                "registry_address",
                "number",
                "subject",
                "body",
                "document_date",
            )
        },
    }
    root.joinpath("dossier.json").write_text(
        json.dumps(letter, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    pleading = {
        "name": "Écritures contentieuses — dossier",
        "description": "Requête ou mémoire provenant des données vérifiées du dossier. Identité du signataire fournie par le coffre.",
        "entrypoint": "main.tex",
        "assets": [
            {"path": path.name, "data": path.read_text(encoding="utf-8")}
            for path in (
                source / "recoursadmin.cls",
                *sorted(source.joinpath("pleadings").glob("*.tex")),
            )
        ],
        "variables": {
            key: {"kind": "text", "required": True}
            for key in (
                "vault_party_name",
                "vault_party_address",
                "court",
                "number",
                "procedure",
                "nature",
                "brief",
                "position",
                "quality",
                "address_intro",
                "coparties",
                "opponents",
                "contested",
                "subject",
                "document_date",
                "signature_city",
                "body",
                "facts",
                "references",
                "relief",
                "exhibits",
            )
        },
    }
    root.joinpath("pleadings.json").write_text(
        json.dumps(pleading, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
