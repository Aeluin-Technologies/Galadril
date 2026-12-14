"""Offline compilation fixtures for the public French administrative class."""

import shutil
import subprocess
import tempfile
import unicodedata
import unittest
from pathlib import Path

import galadril_plugins.recours_contentieux_administratif as plugin

_CLASS = Path(plugin.__file__).parent / "latex" / "recoursadmin.cls"
_PREAMBLE = r"""
\documentclass{recoursadmin}
\GaladrilEnableSignatureFields
\DefinirJuridiction{Tribunal administratif de Nantes}{TA Nantes}{Greffe du tribunal administratif de Nantes}
\DefinirRequerant{Association Exemple}{}{Nantes}{}{requérante}
\DefinirDefendeur{Commune Exemple}{}{Nantes}{représentée par sa maire}
\DeclarerDossier{exercice}{TEST}{rep}
\ChoisirDossier{exercice}
\DateDepot{12 juin 2026}
\VilleSignature{Nantes}
\SousTitreDocument{Exercice sur données fictives}
\DeclarerNorme{urgence}{L.~521-1}{code de justice administrative}[LEGIARTI000006449326]
\DeclarerNorme{refus}{L.~211-2}{code des relations entre le public et l'administration}[LEGIARTI000031367505]
\DeclarerNorme{motifs}{L.~211-5}{code des relations entre le public et l'administration}[LEGIARTI000031367513]
\DeclarerArret{eden}{CE, Sect.}{21 décembre 2018}{409678}[titre={Société Eden},legifrance=CETATEXT000037847465,ecli=ECLI:FR:CESEC:2018:409678.20181221]
\DeclarerPiece{1}{Refus d'autorisation du 4 juin et annexe}
\AjouterPiece{Demande conjointe du 20 mai et plan du site}
\AjouterPiece{Calendrier des ateliers du 18 juin}
"""
_EXAMPLES = {
    "requete": r"""
\NatureActe{requete}
\AjouterPartie{pour}{Collectif Exemple}{co-requérant}{Nantes}{représenté par son président}
\ObjetActe{Annulation du refus du 4 juin 2026 d'autoriser l'occupation de la place}
\begin{document}
\EnteteDocument
\TitrePartie{Rappel des faits et de la procédure}
Le 20 mai, les deux associations ont demandé à installer des ateliers sur la place
le 18 juin (\RefPiece{2}). La maire a rejeté cette demande le 4 juin (\RefPiece{1}).
\TitrePartie{Discussion}
\SousTitre{Sur la recevabilité de la requête}
Le refus fait obstacle à l'installation sollicitée par les deux organisateurs.
Chacun est donc directement concerné par cette décision.
\SousTitre{Sur la légalité externe de la décision attaquée}
\SousSousTitre{Sur l'insuffisance de la motivation}
\SousPoint{La règle applicable}
Le refus entre dans les prévisions du 7\textsuperscript{o} de l'\Norme{refus}.
Aucun secret protégé n'est en cause. L'\Norme{motifs} impose d'exposer par écrit
les raisons de droit et de fait du refus.
\SousPoint{La portée de l'annexe}
La maire invoque un risque pour la circulation. Même lue avec son annexe,
la décision ne précise ni la voie concernée ni la gêne attendue.
Sa motivation est donc insuffisante.
\ParCesMotifs
Les requérants demandent au tribunal d'annuler la décision du 4 juin 2026.
\SignatureActe
\BordereauPieces
""",
    "replique": r"""
\NatureActe{memoire}\TypeMemoire{replique}\NumeroMemoire{2}
\ObjetActe{Portée du plan joint au refus}
\begin{document}
\EnteteDocument
\TitrePartie{Sur le tracé du passage}\label{passage}
La commune soutient que le plan précise l'emplacement de l'obstacle.
Or le trait continu indique la limite de la place. La légende ne désigne
aucun passage à préserver.
\CitationPiece[p.~2]{1}
\TitrePartie{Sur la motivation du refus}
L'annexe ne précise donc pas le risque retenu par la maire (voir \Renvoi{passage}).
La motivation reste insuffisante au regard de l'\Norme{motifs}.
\ParCesMotifs
L'association maintient ses conclusions à fin d'annulation.
\SignatureActe
""",
    "defense": r"""
\NatureActe{memoire}\TypeMemoire{defense}
\Signataire{La maire}
\ObjetActe{Réponse au moyen tiré de l'insuffisance de la motivation}
\begin{document}
\EnteteDocument
\TitrePartie{Sur les motifs du refus}
Le refus mentionne la nécessité de préserver la circulation et renvoie au plan
annexé à la décision (\RefPiece{1}). Ce plan matérialise, selon la commune,
le passage qui doit rester libre.
\TitrePartie{Sur la portée de l'annexe}
La requérante isole le texte de la décision de son annexe. Lue avec ce plan,
la décision permet d'identifier le risque retenu. Le moyen doit dès lors être écarté.
\ParCesMotifs
La commune demande au tribunal de rejeter la requête.
\SignatureActe
""",
    "refere": r"""
\NatureActe{requete}\ModeRefere{suspension}
\AjouterPiece{Copie de la requête en annulation}
\ObjetActe{Suspension du refus du 4 juin 2026}
\begin{document}
\EnteteDocument
L’association demande aussi l’annulation du refus
(\RefPiece{4}). Elle en demande la suspension en vertu de l’\Norme{urgence}.
\TitrePartie{Sur l'urgence}
Les ateliers sont prévus le 18 juin (\RefPiece{3}). Le refus empêche
leur installation. Passé ce jour, il sera trop tard pour
les organiser.
\TitrePartie{Sur le doute sérieux}
Le refus ne
précise pas la voie obstruée (\RefPiece{1}).
Cette lacune crée un doute sérieux quant au respect
de l'\Norme{motifs}.
\ParCesMotifs
L'association demande au juge des référés de suspendre l'exécution
du refus du 4 juin 2026 jusqu'au jugement de la requête en annulation.
\SignatureActe
""",
    "courrier": r"""
\NatureActe{courrier}
\DefinirEnteteInstitutionnel{}{ASSOCIATION EXEMPLE}{Secrétariat}{La présidente}
\ObjetActe{Transmission d'un plan lisible}
\begin{document}
\EnteteDocument
\SalutationCourrier
Je vous adresse une copie plus lisible du plan joint à la demande du 20 mai.
Je vous remercie de la verser au dossier mentionné en objet.
\FormuleCourrier
""",
    "bordereau": r"""
\NatureActe{bordereau}
\begin{document}
\EnteteDocument
\BordereauPieces
""",
    "plein-contentieux": r"""
\ModePleinContentieux
\DeclarerPiece{4}{Facture des frais de réservation}
\AjouterPiece{Avis de remboursement}
\NatureActe{requete}
\ObjetActe{Indemnisation des frais de réservation}
\begin{document}
\EnteteDocument
\TitrePartie{Sur la demande indemnitaire}
L’association limite sa demande aux frais de réservation demeurés à sa charge.
\TitrePartie{Sur le montant du préjudice}
La facture « Réservation » (\RefPiece{4}) s'élève à 300 €. Après remboursement de 200 euros (\RefPiece{5}),
la perte invoquée se limite à 100 euros.
\ParCesMotifs
L'association demande au tribunal de condamner la commune à lui verser 100 euros.
\SignatureActe
""",
}
_REJECTIONS = (
    (r"\NatureActe{inconnu}", "Unknown acte"),
    (r"\TypeMemoire{inconnu}", "Unknown memoire"),
    (r"\ModeRefere{fond}", "Expected a refere"),
    (r"\NumeroMemoire{0}", "Invalid identifier"),
    (r"\DeclarerDossier{a}{42}{inconnu}", "Unknown regime"),
    (r"\AjouterPartie{pour}{}{requérante}{}{}", "Missing value"),
    (r"\AjouterParties{invalid}{a}", "Invalid identifier"),
    (r"\DeclarerPiece{0}{Plan}", "Invalid identifier"),
    (r"\DeclarerPiece{5}{Plan}", "Nonconsecutive exhibit"),
    (r"\DeclarerPiece{3}{Plan}", "Nonconsecutive exhibit"),
    (r"\RefPiece{9}", "Unknown exhibit"),
    (r"\CitationPiece{9}", "Unknown exhibit"),
    (r"\CitePiece{9}", "Unknown exhibit"),
    (r"\Norme{inconnue}", "Unknown norm"),
    (r"\DeclarerNorme{k}{L.~1}{code}[oops]", "Invalid identifier"),
    (r"\DeclarerArret{k}{CE}{date}{n}[url=file:local]", "Invalid identifier"),
    (r"\DeclarerArret{k}{CE}{date}{n}[ecli=oops]", "Invalid identifier"),
)


def _compile(
    root: Path, name: str, source: str
) -> subprocess.CompletedProcess[str]:
    shutil.copyfile(_CLASS, root / _CLASS.name)
    (root / f"{name}.tex").write_text(
        _PREAMBLE + source + "\n\\end{document}\n", encoding="utf-8"
    )
    return subprocess.run(
        ["tectonic", "--only-cached", "--untrusted", f"{name}.tex"],
        cwd=root,
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )


@unittest.skipUnless(shutil.which("tectonic"), "Requires offline Tectonic")
class RecoursAdminTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pdftotext"), "Requires Poppler")
    def test_header_before_registration_and_with_custom_qualification(
        self,
    ) -> None:
        for number in ("", "TEST"):
            with (
                self.subTest(number=number),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp)
                source = (
                    rf"\DeclarerDossier{{nouveau}}{{{number}}}{{rep}}\ChoisirDossier{{nouveau}}"
                    + (
                        r"\QualificationEntete{Qualification personnalisée}"
                        if number
                        else ""
                    )
                    + r"\NatureActe{requete}\begin{document}\EnteteDocument{}"
                )
                result = _compile(root, "header", source)
                self.assertEqual(result.returncode, 0, result.stderr)
                text = subprocess.check_output(
                    ["pdftotext", "-layout", root / "header.pdf", "-"],
                    text=True,
                    timeout=30,
                )
                if number:
                    self.assertRegex(
                        unicodedata.normalize("NFKC", text),
                        r"Dossier\s+n\S*\s*TEST\s+\(Fond\)\s+Qualification personnalisée",
                    )
                else:
                    self.assertIn("Recours pour excès de pouvoir", text)
                    self.assertNotIn("Dossier", text)

    @unittest.skipUnless(shutil.which("pdftotext"), "Requires Poppler")
    def test_inventory_starts_on_a_new_page_with_continuous_pagination(
        self,
    ) -> None:
        for mode in ("annex", "standalone", "generated", "explicit"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                standalone = mode == "standalone"
                source = (
                    r"\NatureActe{bordereau}"
                    if standalone
                    else r"\NatureActe{requete}"
                )
                source += r"\begin{document}\EnteteDocument{}"
                if not standalone:
                    source += r"Fin de la demande."
                if mode == "explicit":
                    source += r"\clearpage"
                if mode == "generated":
                    source += r"\TitreBordereau{Bordereau des pièces}Inventaire vérifié"
                else:
                    source += "".join(
                        rf"\AjouterPiece{{Justificatif du dossier, annexe {index}}}"
                        for index in range(4, 101)
                    )
                    source += r"\BordereauPieces"
                root = Path(tmp)
                result = _compile(root, "inventory", source)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = subprocess.check_output(
                    ["pdftotext", "-layout", root / "inventory.pdf", "-"],
                    text=True,
                    timeout=30,
                )
                pages = output.rstrip("\f").split("\f")
                for number, page in enumerate(pages, 1):
                    self.assertRegex(page, rf"\b{number}/{len(pages)}\b")
                if not standalone:
                    body = pages.pop(0)
                    self.assertIn("Fin de la demande", body)
                    self.assertNotIn("BORDEREAU", body)
                self.assertIn("BORDEREAU DES PIÈCES", pages[0])
                if mode != "generated":
                    self.assertGreater(len(pages), 1)
                    self.assertIn("annexe 100", pages[-1])
                for page in pages:
                    self.assertIn("TA Nantes", page)
                    self.assertIn("TEST", page)

    @unittest.skipUnless(shutil.which("pdftotext"), "Requires Poppler")
    def test_inline_parties_single_object_and_exhibit_attribution(self) -> None:
        source = r"""
\NatureActe{requete}
\DecisionAttaquee{Refus du 4 juin}
\ObjetActe{Annulation du refus du 4 juin}
\begin{document}
\EnteteDocument
La demande a été rejetée.
\CitePiece{1}
\begin{citationjuridique}[{\CitePiece[p.~2]{2}}]
Le site sera accessible.
\end{citationjuridique}
\BordereauPieces"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = _compile(root, "inline", source)
            self.assertEqual(result.returncode, 0, result.stderr)
            pages = subprocess.check_output(
                ["pdftotext", "-layout", root / "inline.pdf", "-"],
                text=True,
                timeout=30,
            ).split("\f")
            body = pages[0]
            self.assertRegex(body, r"POUR[ ]*:[ ]+Association Exemple")
            self.assertRegex(body, r"CONTRE[ ]*:[ ]+Commune Exemple")
            self.assertNotIn("partie défenderesse", body)
            self.assertNotIn("Décision attaquée", body)
            self.assertEqual(body.lower().count("refus du 4 juin"), 1)
            self.assertIn("Le site sera accessible.", body)
            self.assertIn("plan du site (p. 2)", body)
            self.assertIn("Refus d", body)
            self.assertNotIn("??", body)

    def test_refuses_bad_settings_and_undeclared_references(self) -> None:
        for declaration, expected in _REJECTIONS:
            with (
                self.subTest(declaration=declaration),
                tempfile.TemporaryDirectory() as tmp,
            ):
                result = _compile(
                    Path(tmp), "invalid", declaration + r"\begin{document}Essai"
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)

    @unittest.skipUnless(
        all(shutil.which(tool) for tool in ("qpdf", "pdftotext", "pdfinfo")),
        "Requires Poppler and qpdf",
    )
    def test_print_and_signatures(self) -> None:
        for name, source in _EXAMPLES.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = _compile(root, name, source)
                self.assertEqual(result.returncode, 0, result.stderr)
                pdf = root / f"{name}.pdf"
                content = subprocess.check_output(
                    ["pdftotext", "-layout", pdf, "-"], text=True, timeout=30
                )
                metadata = subprocess.check_output(
                    ["pdfinfo", pdf], text=True, timeout=30
                )
                objects = subprocess.check_output(
                    ["qpdf", "--json", "--json-key=qpdf", pdf],
                    text=True,
                    timeout=30,
                )
                self.assertNotIn("Association Exemple", metadata)
                self.assertNotIn("??", content)
                if name in {
                    "requete",
                    "replique",
                    "defense",
                    "plein-contentieux",
                    "refere",
                    "bordereau",
                }:
                    regime = "Référé" if name == "refere" else "Fond"
                    self.assertRegex(
                        content, rf"Dossier\s+n\S*\s*TEST\s+\({regime}\)"
                    )
                    self.assertNotIn("Recours au fond", content)
                if name == "bordereau":
                    self.assertIn("BORDEREAU DES PIÈCES", content)
                    self.assertNotIn('"/Sig"', objects)
                    continue
                field = {"courrier": "sender", "defense": "respondent"}.get(
                    name, "claimant"
                )
                self.assertIn("galadril:" + field, objects)
                if name == "defense":
                    self.assertLess(
                        content.index("Commune Exemple"),
                        content.index("CONTRE"),
                    )
                    self.assertGreater(
                        content.index("Association Exemple"),
                        content.index("CONTRE"),
                    )
                if name == "plein-contentieux":
                    self.assertIn("La facture « Réservation »", content)
                    self.assertIn("L’association limite", content)
                    self.assertIn("300 EUR", content)
                if name == "requete":
                    self.assertIn("Collectif Exemple", content)
                    self.assertIn("Recours pour excès de pouvoir", metadata)
                    self.assertIn(
                        '"/URI": "u:https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000031367513"',
                        objects,
                    )
                    self.assertIn("BORDEREAU DES PIÈCES", content)

    @unittest.skipUnless(shutil.which("qpdf"), "Requires qpdf")
    def test_judgment_link_is_an_https_uri(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = _compile(
                root,
                "judgment",
                r"\begin{document}\FicheArret{eden}\Arret*{eden}",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            objects = subprocess.check_output(
                ["qpdf", "--json", "--json-key=qpdf", root / "judgment.pdf"],
                text=True,
                timeout=30,
            )
            self.assertEqual(
                objects.count(
                    '"/URI": "u:https://www.legifrance.gouv.fr/ceta/id/CETATEXT000037847465"'
                ),
                1,
            )


if __name__ == "__main__":
    unittest.main()
