# Recours contentieux administratif

Le plugin `recours_contentieux_administratif` réunit la recherche juridique,
les spécialistes Pengolo, les modèles LaTeX et la gestion du contentieux
administratif français. Les contextes judiciaire et pénal relèvent du plugin
`contentieux_judiciaire`.

## Installation dans Registry

1. Installer `law` 0.4.0, publier ses modules GOL avec leurs imports versionnés
   et activer `law.algorithm.open_case` 0.4.0 pour le tenant. Le module
   facultatif `law.correspondence` requiert aussi Utils 1.1.0.
2. Installer le présent paquet 0.4.0. Son manifeste référence la définition
   publique `law.socle` 0.7.0, fournie par Law. Publier `law.administratif`
   0.6.0 après ses dépendances et vérifier les empreintes des artefacts
   approuvés. La dépendance Marketplace porte sur la version exacte du
   service d’ouverture de dossier.
3. Activer les [algorithmes de revue](pipelines/README.md) et ouvrir
   **Affaires** dans Studio. Le contexte métier est celui de l’installation
   administrative. Installer Law ne donne aucun droit de consulter un
   dossier préexistant. Les instances et les révisions d’activation restent
   distinctes entre les installations.
4. Pour Pengolo, choisir le contexte
   `recours_contentieux_administratif.administratif`. Charger les deux
   paquets dans le service hébergeant le fournisseur MCP. Son chemin public
   reste `/law/mcp` pour les clients OAuth existants.

## Client ChatGPT

Le [client Galadril](../../../../../integrations/chatgpt/README.md) se construit
indépendamment du plugin. Le fournisseur MCP administratif expose le guide
`galadril-legal-research`, les procédures de recherche et les références
LibreJustice à travers le catalogue des Skills du serveur autorisé. Le client
utilise la même archive avec ou sans cette spécialisation.

## Application métier

La publication 0.4.0 sépare la recherche sur corpus publics (`research/`) de
la gestion contentieuse (`litigation/`). Le fournisseur MCP ne reçoit aucun
accès au dossier. Les [pipelines](pipelines/README.md) soumettent des
propositions. Seul un client habilité peut enregistrer une révision.
Les bibliothèques de recherche, les modèles LaTeX et les procédures des
spécialistes restent distribués avec le même manifeste. Le fournisseur MCP
est épinglé à `recours_contentieux_administratif.mcp.research@0.4.0` dans le déploiement optionnel.

Avec le client authentifié de la plateforme, sélectionner
`recours_contentieux_administratif.algorithm.propose_evidence` et le contexte `law.socle`. Utiliser
`describe` pour chaque définition puis `commit` avec sa révision attendue.
Une affaire peut avoir plusieurs instances via `CaseProceedings`.
L’autorisation de lire une affaire ne donne aucun droit sur ses documents.
Conserver les identifiants et les révisions pour la reprise. Ne jamais
copier des identités privées dans les champs, les titres ou les pièces de
travail transmis aux spécialistes.

### Courrier au greffe depuis une affaire enregistrée

1. Renseigner un `Proceeding` numéroté et une unique `Court` avec son adresse
   publique via `ProceedingCourt`. Relier l’écriture `Filing` à l’affaire et
   à cette instance par `CaseFilings`. Employer `kind = courrier`, un titre
   et un corps de texte ordinaire, sans coordonnées personnelles.
2. Enregistrer séparément les deux valeurs privées dans les emplacements
   `party_name` et `party_address` du coffre pour l’UUID de l’affaire.
   Conserver seulement les références opaques et leurs révisions.
3. Depuis le client du titulaire, appeler
   `litigation.correspondence.prepare_letter(store, case_id=…, proceeding_id=…,
   filing_id=…, signed_on=…)` avec le port de lecture du SDK. Présenter les
   variables et les sept références de provenance au titulaire. Une
   recherche distincte des relations `ProceedingCourt` autorisées contrôle
   l’unicité du greffe, même si le voisinage ne montre qu’une juridiction.
   Une seconde relation, une source manquante ou un dépassement du budget
   de recherche bloque le rendu.
4. Après validation, passer la sélection à
   `litigation.letter_request.reviewed_request(store, draft, bindings)`.
   `LetterBindings` prend la révision d’activation, l’identifiant et la
   version du modèle installé `dossier.json` et les deux références du coffre.
   Toute modification détectée pendant cette relecture impose une nouvelle
   validation. Les contrôles de lecture et la compilation sont distincts.
5. Le client du titulaire envoie directement le résultat à
   `POST /plugin-vault/v1` dans la même session. Le PDF retourné est
   confidentiel. Ne journaliser ni la requête ni le résultat. Ce parcours
   Python ne crée ni envoi, ni copie publique, ni indexation. La compilation
   intégrée et les droits de déploiement restent à vérifier sur la pile réelle.

Les recherches PISTE dans les fonds datés conservent le fonds et la date
demandée dans `fund` et `requested_as_of`. Distinguer cette date de
`retrieved_at` et de la date d’effet effectivement vérifiée dans la source.

## Modèle de document

Pour une affaire persistante, suivre le parcours
[Écritures déterministes](pleadings/README.md). Vérifier les parties,
les références, la numérotation des pièces et la qualité du signataire
avant de valider le document. Le rendu d’une proposition de rédaction
`render_litigation_filing` reste un aperçu à contrôler. Il n’atteste ni
la provenance GOL des champs ni la qualité du signataire.

Dans Pengolo, demander la liste des modèles de documents et choisir
**Contentieux administratif — recoursadmin**. La génération PDF et l'export
du projet sont disponibles si le compilateur de documents est déployé et
si l'administration du tenant a activé les modèles du plugin `recours_contentieux_administratif`.

1. Pour un rendu local, remplacer les marqueurs de `information.tex` par les coordonnées du dossier.
2. Choisir l'acte dans `draft.tex` avec `\input{memoire}`, `\input{requete}`
   ou `\input{courrier}`.
3. Remplacer les champs entre crochets et relire le PDF. Le dossier d'exemple
   utilise le recours pour excès de pouvoir. Pour un autre régime, modifier
   le troisième argument de `\DeclarerDossier` et vérifier la qualification
   affichée.

Déclarer les pièces avec `\DeclarerPiece{numéro}{intitulé}` ou
`\AjouterPiece{intitulé}`. Les citations autonomes, les renvois courts et
le bordereau utilisent respectivement `\CitePiece` (ou `\CitationPiece`), `\RefPiece` et
`\BordereauPieces`.

Déclarer les décisions vérifiées avec
`\DeclarerArret{clé}{juridiction}{date}{numéro}[url=…,ecli=…]`.
Les commandes `\Arret` et `\ArretParenthese` acceptent un repère facultatif,
par exemple `\Arret[pt.~12]{clé}`. La forme étoilée désactive le lien pour
cette citation. `\FicheArret` affiche aussi l'ECLI lorsqu'il est renseigné.

Les sources éditables se trouvent sous `latex/`. Après modification,
reconstruire la ressource distribuée depuis la racine du dépôt.

```sh
uv run plugins/recours_contentieux_administratif/src/galadril_plugins/recours_contentieux_administratif/package_template.py
bazel test //plugins/tests:document_templates_test
```

## État de la confidentialité

Les contextes du plugin exigent une entrée pseudonymisée. Cette exigence est
déclarée dans le manifeste et contrôlée par les contrats génériques de Gateway
et Scribe. Tant qu’une préparation complète et approuvée n’est pas disponible,
les générations et les chargements privés sont refusés avant transmission au
modèle. Le caviardage manuel natif produit une copie à relire, sans attestation
d’anonymisation complète ; il ne débloque pas automatiquement ces contextes.
L’extraction Télérecours reste à implémenter.

Après consentement explicite pour le tour courant et contrôle GOL de
transfert, `current_facts()` ne présente à la coordination que les champs
non secrets autorisés de la racine sélectionnée. Traiter ces valeurs comme
des éléments à vérifier, citer leur révision et ne pas les retransmettre aux
spécialistes. Le consentement ne s’étend pas au tour suivant.

### Remplissage dans Pengolo

Dans un projet de contentieux administratif, le modèle publié `recoursadmin`
utilise les coordonnées de la juridiction et de l’administration enregistrées
pour ce projet. Pengolo demande les champs requis qui manquent puis présente
leurs valeurs pour confirmation avant enregistrement. Le profil du requérant
se renseigne séparément dans **Personnalisation → Profil privé pour les documents**.

Gateway chiffre ce profil par utilisateur et par tenant. Le compilateur
récupère les champs juste avant le rendu et les échappe dans `information.tex`.
Le modèle publié, ses exports de source et les tâches de compilation
contiennent seulement les marqueurs ou les données de rédaction. Les PDF
produits depuis un projet spécialisé sont déposés dans la bibliothèque
personnelle de l’utilisateur. Leur contenu est exclu de l’index et de la
lecture par les outils du chat.

Le déploiement doit activer le plugin de modèles `recours_contentieux_administratif` et le service de
compilation. Fournir à Gateway `PENGOLO_DOCUMENT_VAULT_KEY` sous la forme de
32 octets aléatoires encodés en base64. Fournir une clé aléatoire distincte de
64 caractères hexadécimaux dans `DOCUMENT_COMPILER_BINDING_KEY` à Gateway
et au compilateur uniquement. Conserver la clé du coffre pour relire les
profils existants. Pour compiler les sources manuellement, remplacer les
marqueurs de `information.tex` localement.

## Spécialistes Pengolo

Les instructions se trouvent dans [skills/administratif](skills/administratif).
La rédaction dispose de la [méthode](skills/administratif/methode.md),
du [guide de la classe](skills/administratif/recoursadmin.md) et des
[références procédurales](skills/administratif/references/procedure.md).

- Coordination du dossier
- Faits et pièces
- Recevabilité et procédure
- Recherche de jurisprudence
- Veille juridique
- Revue indépendante de la défense
- Rédaction contentieuse
- Vérification des citations
- Relecture avant validation

Créer dans Pengolo un projet administratif et sélectionner la carte
de l’équipe juridique compatible. Déplier la carte permet de consulter ses
spécialistes. La branche est fixée à la création. Chaque
projet juridique a sa propre bibliothèque. Les conversations et les agents
personnalisés d’un dossier ne se déplacent pas vers un autre projet. Pour une
première analyse, l’équipe réunit notamment Faits et pièces, Recherche de
jurisprudence et Revue indépendante de la défense. Activer la recherche Web
lorsqu'elle est configurée et nécessaire. Les consignes de recherche
prévoient des requêtes publiques dépourvues de données du dossier et la
vérification du texte des décisions dans les bases officielles.
[ArianeWeb](https://www.conseil-etat.fr/arianeweb/),
[Données ouvertes de la justice administrative](https://opendata.justice-administrative.fr/),
[Légifrance](https://www.legifrance.gouv.fr/codes/texte_lc/LEGITEXT000006070933/).

Scribe lance jusqu’à huit spécialistes en parallèle. L’orchestrateur peut
poser jusqu’à deux questions de suivi ciblées, à deux spécialistes distincts,
si le budget de génération le permet. Il peut utiliser les outils autorisés
entre les sections de sa réponse.

L’agent de défense reçoit uniquement les pièces jointes du message que
l’utilisateur choisit expressément de lui communiquer. Sa mission est celle
du skill officiel. Il ne reçoit ni le message, ni l’historique, ni les
préférences, ni les rapports des autres agents. Il n’a aucun outil. Son
rapport est réservé à la synthèse. Lorsque les relances sont possibles,
l’orchestrateur clôt les consultations avant de lire ce rapport.

La rédaction demande de confirmer les coordonnées publiques trouvées à partir
du nom ou de l'adresse d'un organisme. Les informations personnelles restent
des champs à renseigner dans les sources hors du fil. La saisie dédiée et le profil chiffré sont reliés au compilateur comme décrit
ci-dessus.
[Annuaire de l'administration et des services publics](https://www.data.gouv.fr/dataservices/api-annuaire-de-ladministration-et-des-services-publics).

## Télérecours Citoyens

Le futur connecteur devra relever les événements d'un compte autorisé et
rattacher les pièces et mémoires à leur dossier. Avant de choisir son
protocole, il reste à établir les flux d'authentification, les identifiants
stables, les règles de reprise et la provenance des documents. Le mécanisme
d'ingestion autorisée de Gateway constitue le point d'intégration côté
Galadril. [Contrat des connecteurs](../../../../README.md#authorized-input-delivery).

## Ontologies par couches

Le plugin administratif expose le [dossier persistant](ontologies/README.md) dans Studio.
Depuis **Affaires**, créez une affaire puis une instance et reliez-les avec
`CaseProceedings`. Une nouvelle instance conserve son propre numéro de rôle,
y compris en appel. Les imports de chaque module sont versionnés.

| Paquet              | Contenu propre                                                                                                        |
| ------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `law.socle`         | Dossier, instance, juridiction, partie, jugement rendu et article.                                                    |
| `law.ecritures`     | Une écriture avec son type : requête, mémoire en défense, en réplique ou complémentaire ; son auteur et son instance. |
| `law.moyens`        | Moyens reliés aux écritures, aux articles et aux jugements cités.                                                     |
| `law.preuves`       | Pièces, numérotation, document source et référence de fichier.                                                        |
| `law.contentieux`   | Composition des quatre couches et contrat d’extraction du dossier.                                                    |
| `law.administratif` | Instance et juridiction administratives, acte attaqué et document qui le révèle.                                      |

Le jugement conserve son dispositif et sa source. Utilisez un pseudonyme
pour chaque partie. Décrivez sa qualité et son mode de représentation dans
`Participation`, puis associez celle-ci, la partie et son éventuel représentant
à l’instance via `Appearance`. Les coordonnées privées destinées au document
final restent dans le coffre.

Une pièce reçoit son propre numéro dans une instance. Pour produire à nouveau
le même document, créez une autre pièce associée au document de la bibliothèque.
Les droits portant sur ce document restent indépendants de ceux du dossier.

### Compatibilité

Le socle 0.6.0 remplace le mode de représentation global par une participation
contextualisée. Vérifiez le mandat dans chaque instance avant toute migration.
Les révisions antérieures restent liées à leur schéma d’origine. La publication
ne convertit aucune donnée automatiquement. Le module facultatif
`law.correspondence` exige Utils 1.1.0. Les autres modules fonctionnent sans
cette dépendance.
