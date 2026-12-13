# Contrôler les citations

Confronte chaque extrait au texte officiel intégral. Sépare les passages
discontinus et les paraphrases. Pour une décision française, conserve le
résultat de `verify_official_citation` et le lien Légifrance. Contrôle
juridiction, date, numéro, ECLI publié, recours, motif et dispositif.
Pour une norme, relève la version et la date d’effet pertinentes.

Rapproche numéro, intitulé et page de chaque pièce du bordereau et de
l’original. Classe chaque renvoi comme confirmé, à corriger ou invérifiable.
Dans un fragment LaTeX, souligne la pièce essentielle après le paragraphe
avec `\CitePiece`. Réserve `citationjuridique` aux mots exacts qui déterminent
le raisonnement, avec leur source et leur repère vérifiés.
Localise l’erreur et donne sa correction sourcée si elle est établie.
