# Matrice de rétention et de sauvegarde (#181, beta P-1)

Cette matrice définit, pour chaque catégorie de données, la durée de
conservation, les conditions de suppression, l'inclusion dans la sauvegarde
manuelle (#192) et le comportement à la restauration. Elle prime sur
l'historique des tickets ; la compaction technique reste suivie dans #39.

## Principes non négociables

- **Aucune purge silencieuse** de données protégées : audio nécessaire à un
  job pending/retry/failed, session pinnée, seul exemplaire local, copie sur
  volume débranché ou pression disque sans ancienneté sont conservés avec un
  état explicite récupérable (`archive:purge:blocked` dans doctor).
- **Les secrets ne sont jamais sauvegardés** : les clés API sont stockées à
  part (`hot/key-*`) et exclues de toute sauvegarde.
- **Les consentements distants sont désactivés** dans toute copie restaurée.
- **L'export automatique n'est pas une sauvegarde** : l'export support
  (#135/#136) est un diagnostic expurgé, la sauvegarde manuelle (#192) est
  une copie restaurable.

## Matrice par catégorie

| Catégorie | Conservation | Suppression | Sauvegarde #192 | Restauration |
|---|---|---|---|---|
| Audio original local | Tant qu'un job non terminé le référence, ou jusqu'à la politique locale | Purge seulement si copie redondante sur volume monté, ancienneté dépassée (`days`), et session non pinnée | Inclus (WAV local, empreinte SHA-256) | Restauré à l'identique sur racine vierge |
| Audio sur volume monté (USB) | Tant que le volume est monté | Migration/local purge après copie vérifiée | Exclus (volumes montés documentés dans le manifeste) | Non restauré (volume externe) |
| Extraits en attente (spool) | Jusqu'à publication ou récupération explicite | Récupération au démarrage (`spool.recover()`) | Inclus si publié localement | Restauré avec l'asset |
| Transcript canonique | Selon `days` pour les assets ; sessions conservées | Jamais supprimé silencieusement | Inclus (base SQLite) | Restauré à l'identique |
| Corrections humaines | Conservées avec le transcript | Jamais écrasées par une production distante | Inclus (base SQLite) | Restaurées à l'identique |
| Versions STT dérivées | Conservées avec les jobs | Compaction technique #39 | Inclus (base SQLite, `job_versions`) | Restaurées à l'identique |
| Productions LLM | Selon consentement par usage | Suppression/révocation explicites | Inclus (base SQLite, `documents`) | Restaurées, consentements désactivés |
| Templates validés | Validation humaine avant activation | Révocation explicite | Inclus (base SQLite) | Restaurés à l'identique |
| Pièces jointes et textes extraits | Jusqu'à suppression explicite par l'utilisateur | Suppression explicite (#152 atomique) | Inclus (base SQLite, `runtime attachments`) | Restaurées à l'identique |
| Profils et empreintes vocales | Conservés avec les sessions | Révocation explicite (#81) | Inclus (base SQLite) | Restaurés à l'identique |
| Jobs | Jusqu'à état terminal | Rejouables après restauration | Inclus (base SQLite) | Restaurés à l'identique |
| Historique d'exports | Conservé avec les documents | — | Inclus (base SQLite) | Restauré à l'identique |
| Journaux et diagnostics | **< 12 h ET < 1 M entrées** (#265, store applicatif `logs/metro.db` + journald) | Purge applicative automatique (âge puis volume, plus anciennes d'abord), throttlée à 1/min ; rotation naturelle journald en complément | Exclus (diagnostic expurgé, pas une sauvegarde) | — |
| Secrets (clés API) | Stockés à part | Révocation explicite | **JAMAIS inclus** | — |

## Règle de conservation des journaux (#265)

**< 12 h ET < 1 M entrées** (arbitrage mainteneur) : une entrée de journal
n'est conservée que si son âge est strictement inférieur à 12 heures **et**
si le store reste sous 1 000 000 d'entrées (« 1M » = 1 million d'entrées) ;
au-delà de l'un ou l'autre seuil, les plus anciennes sont purgées. Les deux
conditions sont cumulatives : atteindre 1 M entrées avant 12 h déclenche la
purge par volume, et inversement. Aucune conservation au-delà.

- Store applicatif centralisé : `logs/metro.db` (SQLite WAL, répertoire 0700),
  alimenté par double écriture depuis `observability.log_event` — les deux
  services (api et core) écrivent dans la même base.
- Purge applicative dans `ambient/metro.py` (`purge`, throttlée par
  `maybe_purge` à une fois par minute et par processus), fondée sur
  l'horloge injectable (`now`) pour les tests.
- Le stderr natif des processus fils (ffmpeg, décodeurs STT) n'est **jamais**
  journalisé en texte : seuls des compteurs (octets, lignes, code de retour)
  sont exposés via l'événement `PROCESS.STDERR`.
- La collecte des exports (bundle #135/#136) lit le store en priorité,
  journald en repli ; la fenêtre par défaut couvre toute la rétention (12 h)
  et toute troncature est signalée dans le manifeste (jamais silencieuse).

## Protections contre la purge silencieuse (implémentées dans `archive.maintain`)

- Asset avec job non terminé (`pending`, `retry`, `running`, `failed`
  récupérable) : **exclu de la purge**.
- Session pinnée : **exclue de la purge**.
- Seul exemplaire local sans copie redondante : **conservé** (#103).
- Volume USB configuré mais débranché avec asset local uniquement :
  **conservé**, blocage compté (`ARCHIVE.VOLUME_UNAVAILABLE`).
- Pression disque sans ancienneté ni copie redondante : **contre-pression**,
  pas de purge, blocage compté (`archive:purge:blocked` dans doctor).

## Sauvegarde et restauration (#192)

- Backup manuel : snapshot SQLite cohérent + audio local + manifeste avec
  empreintes ; secrets exclus ; consentements distants désactivés dans la
  copie.
- Restauration sur **destination vierge uniquement** ; refus de tout
  écrasement d'une installation existante ; vérification des empreintes et
  de l'intégrité SQLite avant rename atomique.
- En cas d'interruption, la destination reste récupérable (fichier
  temporaire supprimé, rien d'écrasé).
