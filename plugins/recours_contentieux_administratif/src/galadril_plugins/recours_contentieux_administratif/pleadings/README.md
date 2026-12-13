# Écritures déterministes

Le client du titulaire prépare une requête ou un mémoire avec les méthodes
`get` et `search` de `InstanceStore`. Ce parcours Python utilise le contexte
de `recours_contentieux_administratif.algorithm.propose_evidence` et une
seule publication active de `law.socle` en version `0.7.0`.

## Préparer les données

| Élément | Source et contrôles |
| --- | --- |
| Affaire, instance, écriture | `CaseProceedings` et `CaseFilings` doivent relier les trois identifiants choisis. `ProceedingCourt` désigne une seule juridiction. |
| Régime | Renseigner `Proceeding.procedure` avec `exces_pouvoir`, `plein_contentieux`, `refere_suspension`, `refere_liberte`, `refere_mesures_utiles`, `refere_modification`, `fond`, `appel`, `cassation` ou `autre`. Le numéro de greffe est facultatif. En annulation pour excès de pouvoir et en suspension, le modèle exige une décision liée par `ProceedingContestedActs`. |
| Signature | Confirmer la date et, si elle est connue, la commune de signature dans `Selection.signature_city`. Laisser le champ absent pour afficher uniquement la date. Ne pas transmettre l’adresse du coffre. Après migration, fournir une adresse brute au coffre et supprimer les anciennes formules préfixées pour éviter les doublons. |
| Nature de la partie | Dans `Party.party_kind`, choisir `natural_person` (personne physique), `legal_person` (personne morale) ou `other`. Sans information, omettre le champ. Pour le signataire, le coffre fournit l’adresse seule, sans formule introductive. |
| Représentation | Choisir `self_represented` uniquement si la partie agit elle-même. Pour `counsel`, `agent` ou `statutory_representative`, relier le représentant à cette comparution. L’absence de lien ne signifie pas que la partie agit sans avocat. |
| Parties | Relier les deux camps via `ProceedingClaimants` et `ProceedingDefendants`. Pour chaque partie, créer une `Appearance` avec sa qualité dans `Participation` et, le cas échéant, son représentant dans le rôle `representative`. Pour une personne morale, renseigner son siège public dans `Party.public_postal_address`, puis sa représentation statutaire dans `Participation.representation` avec `statutory_representative`. Vérifier le mandat et la qualité avant signature. |
| Objet | `Filing.title` énonce la demande. Reprendre la désignation exacte de l’acte et sa date une seule fois. La date de l’acte peut être écrite en toutes lettres. Ne pas répéter les parties dans l’objet. |
| Faits et procédure | Chaque `CaseTimeline` doit désigner l’affaire, l’instance et l’écriture. Chaque `TimelineEntry` indique la date ISO, une phrase et les documents qui l’étayent. Si la date manque dans la phrase, le client l’intègre au début. Qualifier les faits sans transformer une allégation en fait acquis. |
| Discussion | Avec une chronologie liée, `Filing.body` contient la discussion. Séparer les paragraphes par une ligne vide. Pour un REP, le client peut insérer les repères autonomes `[recevabilite]`, `[externe]`, `[interne]` et `[accessoires]` selon les questions effectivement traitées. Un paragraphe `[moyen]Sur …` ouvre un moyen numéroté. Le modèle prend en charge les niveaux du plan. En l’absence de chronologie, les anciennes écritures conservent leur corps complet. |
| Acte | `Filing.kind` accepte `requete`, `complementaire`, `replique`, `defense`, `duplique`, `recapitulatif` ou `observations`. Vérifier le camp de l’auteur. |
| Conclusions | Lier les `Position` de l’auteur à cette écriture par `CasePositions`. Chaque texte distinct de `relief` est repris une fois. Si l’ordre compte, réunir les demandes hiérarchisées dans un seul texte. Séparer les demandes à l’infinitif par une ligne vide. La classe adresse les demandes à la juridiction et les numérote dans l’ordre. |
| Sources | Relier chaque `ResearchNote` par `CaseResearch` à la position et à l’instance. Vérifier le texte officiel, la version, la date d’application et le passage cité. `AuthorityTreatment` fournit le lien vers `AuthorityCitation` et son repère. Employer des dates `AAAA-MM-JJ`. Le contrôle des dates ne vérifie pas lui-même l’autorité ni la portée de la source. |
| Pièces | `CaseExhibits` doit préciser affaire, instance et écriture. Chaque `Exhibit` doit comporter au moins un document Library accessible dans `body.documents`. `Exhibit.number` va de 1 à 9999, sans zéro initial, doublon ni trou. Le premier numéro est 1 pour la requête. Vérifier la continuité avec les dépôts antérieurs pour chaque mémoire. |

## Vérifier le texte avant compilation

Pour chaque pièce, conserver son empreinte et son lien Library. Donner un
intitulé précis permettant de distinguer les originaux. Indiquer la nature,
l’objet et, si elle est établie, la date. Ne pas recopier le nom de fichier.
Les codes de recherche restent dans les références de provenance. Un code
résiduel dans les faits, la discussion, le dispositif ou une pièce bloque
le rendu. Reprendre la rédaction à la source sans modifier le PDF.

## Produire les renvois

Le compilateur remplit `pieces.tex` avec les intitulés échappés du bordereau.
Le fichier principal le charge avant la discussion. Pour chaque événement,
placer le document décisif en premier dans `body.documents`. Le premier original
commun avec une pièce de cette écriture déclenche un renvoi gris cliquable.
Le client refuse un original associé à plusieurs numéros. Le bordereau commence
sur une nouvelle page et conserve le pied de page et la pagination de l’acte.

## Relire puis compiler

1. Dans la session autorisée, appeler `prepare_pleading(store, selection)`.
   Construire `Selection` avec `case_id`, `proceeding_id`, `filing_id`,
   `author_id` (identifiant de la partie signataire) et `signed_on` (date).
2. Présenter les variables et les sources au titulaire. Vérifier notamment
   les qualités, le mandat, la liste des parties et l’exhaustivité des pièces.
   Le résultat porte sur les enregistrements accessibles. Le plafond de
   64 sources inclut les relations. Une page de relations saturée bloque
   la préparation. Le modèle accepte un seul signataire privé par acte.
   Son nom et son adresse proviennent du coffre de l’affaire. Les autres
   parties et représentants doivent être publics ou pseudonymisés. Ne
   jamais recopier une identité protégée dans le corps ou les intitulés.
3. Après validation, appeler `reviewed_pleading(store, draft, bindings)`.
   Utiliser `litigation.letter_request.LetterBindings` avec la révision
   d’activation, les identifiants du modèle installé `pleadings.json` et les
   références révisées de `party_name` et `party_address`. Le client relit
   les sources et refuse toute divergence, y compris un changement de pièce
   jointe. Le champ `document.sources` contient chaque identifiant GOL et sa
   révision, affaire comprise. Les identifiants de fichiers restent dans le
   dossier. La relecture et la compilation constituent deux opérations distinctes.
4. Adresser directement le résultat à `POST /plugin-vault/v1` dans cette
   session. Gateway contrôle l’affaire, le modèle et les références.
   La requête est limitée à 32 Kio. Aucun texte LaTeX de substitution
   n’est accepté par cette voie. Ne transmettre ni brouillon, ni requête,
   ni PDF à un modèle ou à la journalisation. Contrôler le PDF et les
   champs de signature avant tout usage. Aucun dépôt n’est effectué.
