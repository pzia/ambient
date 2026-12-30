# Brand guide — Ambient / champ acoustique

## 1. Symbole principal

Le symbole se compose d'un point-source et de trois quarts d'anneau. Garder les arcs arrondis mais tout le reste de l'UI volontairement plus carré.

### Zone de protection

Autour du symbole, conserver au minimum une marge égale au diamètre du point-source. Ne pas coller le symbole à une bordure ou à une autre icône.

### Taille minimale

- favicon : variante dédiée dans `assets/favicons/favicon.svg` ;
- interface : 20 px recommandé, 16 px minimum ;
- logo : 32 px et plus.

Ne pas utiliser le SVG principal à 16 px si le navigateur rend les traits de façon floue : utiliser le favicon simplifié.

## 2. États

| État | Asset | Couleur recommandée | Libellé UI |
| --- | --- | --- | --- |
| Prêt / arrêté | `ambient-mark.svg` | Ambient cobalt / neutre | `Prêt` ou `Enregistrement arrêté` |
| Recording | `ambient-mark-recording.svg` | erreur / rouge sémantique | `Enregistrement en cours` |
| Live transcript | `ambient-mark-live.svg` | Ambient cobalt / action | `Transcription live active` |
| Indisponible | `ambient-mark-unavailable.svg` | texte désactivé | `Service indisponible` |

## 3. Formes

- coins : 0 à 4 px maximum ;
- séparateurs : 1 px ;
- accent d'état : barre verticale 4 px ;
- éviter les cartes flottantes très arrondies et les ombres lourdes ;
- garder beaucoup d'espace blanc et une grille simple.

## 4. Typographie

Le kit ne distribue aucune police. Utiliser la typographie du produit hôte. Dans un projet DSFR, laisser le DSFR gérer la typographie. Dans une UI autonome, la pile système fournie dans `ambient-components.css` est volontairement neutre.

## 5. Hero / illustrations

L'illustration `ambient-hero-rings.svg` peut être utilisée en arrière-plan de hero, empty state ou page d'accueil. Elle doit rester secondaire : opacité faible et pas de texte posé directement sur les anneaux sans fond de contraste.

## 6. À éviter

- transformer le symbole en microphone ;
- multiplier les couleurs dans les arcs ;
- appliquer des gradients « tech » au logo principal ;
- arrondir fortement les cartes ou boutons ;
- reprendre la Marianne, le bloc-marque de l'État ou d'autres assets officiels comme partie du logo Ambient.
