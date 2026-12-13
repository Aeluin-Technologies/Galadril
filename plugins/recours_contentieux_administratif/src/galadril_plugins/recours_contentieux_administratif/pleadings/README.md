# Écritures déterministes

Le client du titulaire prépare une requête ou un mémoire avec les méthodes
`get` et `search` de `InstanceStore`. Ce parcours Python utilise le contexte
de `recours_contentieux_administratif.algorithm.propose_evidence` et une
seule publication active de `law.socle` en version `0.6.0`.

## Préparer les données

| Élément | Source et contrôles |
| --- | --- |
| Affaire, instance, écriture | `CaseProceedings` et `CaseFilings` doivent relier les trois identifiants choisis. `ProceedingCourt` désigne une seule juridiction. |
| Régime | Renseigner `Proceeding.procedure` avec `exces_pouvoir`, `plein_contentieux`, `refere_suspension`, `refere_liberte`, `refere_mesures_utiles`, `refere_modification`, `fond`, `appel`, `cassation` ou `autre`. Le numéro de greffe est facultatif. En annulation pour excès de pouvoir et en suspension, le modèle exige une décision liée par `ProceedingContestedActs`. |
| Parties | Relier les deux camps via `ProceedingClaimants` et `ProceedingDefendants`. Pour chaque partie, créer une `Appearance` avec sa qualité dans `Participation` et, le cas échéant, son représentant. |
| Objet et développement | `Filing.title` fournit la demande. L’objet intègre les actes liés et leur date. Vérifier qu’aucune mention n’est répétée sous une autre forme. `Filing.body` contient les faits, la procédure et la discussion en texte brut relu, avec les titres et les renvois utiles. Séparer les paragraphes par une ligne vide. La classe ajoute le titre de l’acte, la formule finale et la signature. |
| Acte | `Filing.kind` accepte `requete`, `complementaire`, `replique`, `defense`, `duplique`, `recapitulatif` ou `observations`. Vérifier le camp de l’auteur. |
| Conclusions | Lier les `Position` de l’auteur à cette écriture par `CasePositions`. Chaque texte distinct de `relief` est repris une fois. Si l’ordre compte, réunir les demandes hiérarchisées dans un seul texte. Les identifiants ne confèrent aucune priorité juridique. |
| Sources | Relier chaque `ResearchNote` par `CaseResearch` à la position et à l’instance. Vérifier le texte officiel, la version, la date d’application et le passage cité. `AuthorityTreatment` fournit le lien vers `AuthorityCitation` et son repère. Employer des dates `AAAA-MM-JJ`. Le contrôle des dates ne vérifie pas lui-même l’autorité ni la portée de la source. |
| Pièces | `CaseExhibits` doit préciser affaire, instance et écriture. Chaque `Exhibit` doit comporter au moins un document Library accessible dans `body.documents`. `Exhibit.number` va de 1 à 9999, sans zéro initial, doublon ni trou. Le premier numéro est 1 pour la requête. Vérifier la continuité avec les dépôts antérieurs pour chaque mémoire. |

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
