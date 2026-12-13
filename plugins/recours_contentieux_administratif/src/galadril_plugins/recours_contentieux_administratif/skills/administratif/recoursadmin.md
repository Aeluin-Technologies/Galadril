# Composer avec recoursadmin.cls

## Choisir le mode de production

- Dans le client privé, sélectionne affaire, instance, écriture, auteur,
  date et lieu confirmé. `prepare_pleading` résout les données GOL.
  Signale les incohérences. Après relecture, `reviewed_pleading` revérifie
  les révisions. Réserve les liaisons au coffre au client. Pour les autres
  parties, n’utilise que des données publiques ou pseudonymisées.
- Modèle `pleadings`. Relie faits et pièces à l’écriture par `CaseTimeline`
  et `CaseExhibits`. Vérifie les originaux dans Library. Le compilateur
  charge `pieces.tex`. La classe cite la première pièce de chaque fait
  avec `\CitePiece` et crée le bordereau paginé à part. Ne les recopie pas.
- Dossier pseudonymisé. Utilise `validate_dossier`, puis
  `render_litigation_filing` avec `filing_id`.
- Modèle `recoursadmin`. `main.tex` lit `information.tex` puis `draft.tex`.
  Donne seulement le corps à `compile_document`. Échappe les extraits.
  Ni préambule, ni paquet, ni lecture de fichiers, ni commande système.
  Ne place jamais les valeurs du coffre dans le code ou la conversation.
- Courrier privé du dossier. Utilise ses champs dédiés sans cette classe.

## Paramétrer l’acte avant le corps

Les noms entre accolades indiquent les arguments dans leur ordre.
Les crochets signalent une option. Les clés de dossier, norme et arrêt
sont uniques dans leur catégorie. Commence par une lettre ASCII ou un
chiffre, puis utilise ces caractères ou `_.:-`, sur 96 caractères au plus.
Numérote les mémoires et les pièces de 1 à 9999 sans zéro initial.

1. Le modèle renseigne `\DefinirJuridiction{nom}{nom court}{adresse du greffe}`,
   `\DeclarerDossier{clé}{numéro}{mode}`, puis `\ChoisirDossier{clé}`.
   Ne redéclare pas la clé `courant`. Laisse le numéro vide si inconnu.
   La date confirmée passe par `\DateDepot{date}`, la ville par
   `\VilleSignature{ville}`. Utiliser le lieu de signature confirmé par l’auteur,
   par exemple sa commune si la signature y a lieu. Ne jamais le déduire du
   tribunal ni lire une adresse privée. Sans lieu, omettre la commande.
   Le rendu est « Fait à [ville] le JJ/MM/AAAA. » ou « Le JJ/MM/AAAA. ».
2. Adapte le mode de l’instance active avec `\ModeREP` (`rep`),
   `\ModePleinContentieux` (`plein-contentieux`), `\ModeFond` (`fond`
   générique), `\ModeAutre` ou `\ModeRefere{suspension}`. Les autres
   valeurs de référé sont `liberte`, `mesures-utiles`, `conservatoire` et
   `modification`. Les modes de dossier `appel` et `cassation` distinguent
   les voies de recours. La classe affiche « Dossier n° X (Fond) » ou
   « Dossier n° X (Référé) » sous la juridiction. Sans numéro, elle affiche
   la procédure seule. N’ajoute ni numéro fictif ni seconde ligne de dossier.
   Réserve `\QualificationEntete{texte}` à une précision spécifique.
3. Déclare `\NatureActe{requete}`, `memoire`, `courrier`, `note`,
   `note-delibere` ou `bordereau`. Pour un mémoire, précise
   `\TypeMemoire{replique}`, `defense`, `duplique`, `complementaire`,
   `recapitulatif` ou `observations`. Utilise `\NumeroMemoire{numéro}`
   uniquement si établi. `\ObjetActe{objet}` résume la demande.
   `\TitreDocumentLibre{titre}` remplace le titre automatique.
   `\SousTitreDocument{texte}` apporte une précision.
4. Le modèle peut déjà fournir `\DefinirRequerant{nom}{civilité}{adresse}{courriel}{qualité}`
   et `\DefinirDefendeur{nom}{définition}{siège}{représentation}`.
   En défense et en duplique, vérifie l’inversion des parties principales.
   Pour une autre position, précise `\PositionAuteur{requerant}` ou
   `\PositionAuteur{defendeur}`. Ajoute chaque autre partie une seule fois
   avec `\AjouterPartie{pour}{nom}{qualité}{adresse}{représentation}`
   ou le premier argument `contre`. Ces deux rubriques sont explicites,
   quel que soit l’auteur. Garde `\AjouterParties{pour}{bloc}` et
   `\AjouterParties{contre}{bloc}` pour les blocs déjà préparés par
   le modèle. Place le nom sur la ligne de POUR ou CONTRE. Laisse la
   définition du défendeur vide si elle répète sa seule qualité de partie.
   Dans l’objet, indique la demande et identifie l’acte par son auteur, sa
   date, sa référence et sa portée. Ne crée aucune rubrique supplémentaire.
   La commande historique `\DecisionAttaquee` sert de repli sans objet.
   Réserve `\Signataire{nom}` au rendu autorisé.

## Citer à partir des données vérifiées

- Pièces. Déclare `\DeclarerPiece{numéro}{intitulé}` dans l’ordre du
  bordereau. Commence à 1 ou au prochain numéro établi pour les productions
  ultérieures. `\AjouterPiece{intitulé}` attribue le suivant.
  `\DernierePiece` désigne la dernière déclaration. Après le paragraphe,
  mets en valeur la pièce déterminante avec `\CitePiece[p.~2]{numéro}`.
  Le renvoi gris reprend son intitulé et pointe vers le bordereau. Omettre
  le repère s’il est inconnu. Garde `\RefPiece{numéro}` dans la phrase
  pour un appui secondaire. Évite de citer deux fois la même pièce au
  même endroit. `\CitationPiece` reste compatible. Ne renumérote jamais
  une pièce déjà produite.
- Norme. Utilise `\DeclarerNorme{clé}{article}{code}[identifiant]` puis
  `\Norme{clé}`. L’identifiant Légifrance doit correspondre à la version
  vérifiée à la date utile.
- Décision. Déclare `\DeclarerArret{clé}{juridiction}{date}{numéro}`.
  Les options finales entre crochets peuvent préciser `titre`, `ecli`,
  `legifrance` et `fonds=ceta` (CETATEXT) ou `fonds=juri` (JURITEXT).
  Si tu utilises `url`, choisis une source officielle HTTPS vérifiée et
  omets `legifrance`. Cite par
  `\Arret[point]{clé}` ou `\ArretParenthese[point]{clé}`.
  La forme étoilée supprime le lien. `\FicheArret{clé}` détaille la référence.
- Verbatim. Place uniquement l’extrait exact entre
  `\begin{citationjuridique}[source]` et `\end{citationjuridique}`.
  Quand les termes mêmes d’une pièce commandent l’analyse, introduis un
  bref passage puis explique son incidence. Remplace le renvoi autonome
  par l’attribution intégrée. Les accolades protègent l’option imbriquée.

~~~tex
\begin{citationjuridique}[{\CitePiece[p.~2]{1}}]
[Transcrire exactement le passage vérifié, sans ajouter de guillemets.]
\end{citationjuridique}
~~~

Pour une norme ou un arrêt, attribue de même avec `[{\Norme{clé}}]` ou
`[{\Arret[point]{clé}}]`. Une paraphrase reste dans le raisonnement.
Dans le modèle GOL à champs littéraux, n’insère aucune commande TeX
dans les données. Réserve ces commandes aux fragments LaTeX autorisés.

Exemple de déclarations pour des sources effectivement pertinentes.
Vérifie à nouveau la version et les motifs avant emploi.

~~~tex
\DeclarerNorme{contenu}{R.~411-1}{code de justice administrative}[LEGIARTI000006449919]
\DeclarerArret{eden}{CE, Sect.}{21 décembre 2018}{409678}[titre={Société Eden},legifrance=CETATEXT000037847465]
~~~

Dans le corps, utilise `\Norme{contenu}` pour le contenu de la requête et
`\ArretParenthese[points 8 à 12]{eden}` pour l’ordre d’examen des moyens
si la question se pose. Les numéros d’articles se donnent sans le mot
« article ». Les identifiants LEGIARTI, CETATEXT et JURITEXT comportent
douze chiffres après leur préfixe.

## Structurer et conclure

Commence par `\begin{document}` puis `\EnteteDocument`. Pour les quatre
niveaux du plan, enchaîne `\TitrePartie{texte}`, `\SousTitre{texte}`,
`\SousSousTitre{texte}` et `\SousPoint{texte}` selon les besoins. Place
`\label{clé}` après le titre et `\Renvoi{clé}` au point de renvoi.
`\NumeroterParagraphes` active la numérotation des `\ParagrapheNumerote`.
Après `\ParCesMotifs`, utilise `\ConclusionsGOL{...}` avec une ligne vide entre les demandes. Termine par
`\SignatureActe`, puis `\BordereauPieces` si des pièces sont produites, enfin
`\end{document}`. La commande ouvre une page distincte. Les pages du
bordereau conservent le pied de page avec la juridiction et le numéro
d’instance lorsqu’il est connu. La pagination est continue et le total inclut
toutes les pages du bordereau. Ne réinitialise pas le compteur.
Pour un bordereau autonome, utilise
`\NatureActe{bordereau}` et garde l’en-tête sur la première page.

Pour une lettre, précise au besoin `\DestinataireCourrier{adresse}` dans
le modèle. Après l’en-tête, utilise `\SalutationCourrier`, le corps et
`\FormuleCourrier` qui inclut la signature. Ne la double pas.

Le modèle active les champs avec `\GaladrilEnableSignatureFields`.
`\SignatureActe` reprend par défaut le nom de la partie principale
du côté de l’auteur. Vérifie le mandat et le signataire. Les champs PDF
`galadril:claimant`, `galadril:respondent` et `galadril:sender`
correspondent au requérant, au défendeur et à l’expéditeur. Laisse
au modèle les métadonnées publiques de nature et de procédure.

Contrôle les pages du PDF, les liens, l’inventaire et les champs de
signature vides. Une référence non résolue, une partie omise ou une
signature mal attribuée bloque la remise. Un champ vide ne signe rien.

### Personne et représentation

Lire `Party.party_kind` et la `Participation` de cette instance. Employer
« demeurant » pour une personne physique et « dont le siège est situé »
pour une personne morale. Sans nature connue, conserver une adresse neutre.
Réserver « agissant en son nom propre, sans avocat » à une personne physique
explicitement `self_represented`. Pour un avocat, un mandataire ou un
représentant légal, vérifier le lien `Appearance.representative` et la qualité.
Ne jamais déduire un mandat ou une dispense de l’absence de renseignement.
Le modèle GOL ajoute ces mentions. Ne pas les répéter dans le corps du texte.
