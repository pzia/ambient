# Expertise #137 — finales Tiny manquantes et erreurs silencieuses

Statut : instrumentation livrée (#147 puis présente évolution) et expertise sur
journal réalisée (commentaires du ticket) ; mesures sur poste cible restantes
(#89). Priorité conservée **P1** : les faits mesurés ne confirment pas des
plantages silencieux génériques.

## 1. Faits mesurés (session 11 du 31/12/2026, journal JSONL analysé)

- 122 assets : 11 `completed` (tous `tries=0`), 110 `failed` (tous `tries=3`,
  soit 90,2 %), 1 `pending` (`tries=2`). Tous les jobs en échec ont une
  échéance `due` non nulle.
- Journal (771 lignes, SHA-256 `6a6876696066de84799e7374d40e9c03758ffd1c4463e4113c840ba01df42400`).
  752 événements Ambient rattachés à la session 11 : **376 `JOB.STARTED` Tiny,
  366 `JOB.EMPTY_TRANSCRIPT`, 10 `JOB.COMPLETED`, 0 `JOB.RETRY`**. Chaque
  tentative a un événement terminal apparié, aucun orphelin.
- Sur les 110 jobs `failed` : 99 ont leurs 3/3 tentatives journalisées, toutes
  `EMPTY` ; 3 n'ont que leur dernière tentative dans la fenêtre (également
  `EMPTY`) ; 8 sont antérieurs au journal et restent inclassables. Les 11 jobs
  `completed` n'ont aucun `EMPTY`.
- Durées `STARTED → EMPTY` : minimum 0,343 s, médiane 1,364 s, p95 2,653 s,
  maximum 4,115 s. Pour les 10 succès : médiane 7,307 s, maximum 14,598 s.
- Lecture du code : `TINY.EMPTY_TRANSCRIPT` suppose un code retour 0, un JSON
  lisible, l'absence de texte de commit et `_has_speech(pcm)` vrai. Un crash
  natif, un timeout ou un JSON invalide passerait par `JOB.RETRY`
  (`TINY.NATIVE_EXIT` / `TINY.TIMEOUT` / `TINY.INVALID_JSON`) — or le journal
  n'en contient **aucun**.

## 2. Hypothèses (non faites acquises)

- **Piste prioritaire** : un VAD/décodeur qui ne produit aucun commit sur
  parole, ou un faux positif du détecteur RMS (`_has_speech`, seuil 180). Les
  finales vides arrivent vite (médiane 1,4 s contre 7,3 s pour un succès),
  compatible avec un rejet précoce plutôt qu'un plantage en cours d'inférence.
- **Preview Live** : angle mort historique (exceptions ignorées, `stderr`
  jeté) — instrumenté depuis #147 (`PREVIEW.STARTED`/`STOPPED`/`TIMEOUT`/
  `ERROR` à codes stables + correctif de reprise : course sur `started` réarmé
  avant `slot.release()`, lock par instance ajouté).
- La promotion **P0** n'est justifiée que si une reproduction sur le poste
  cible confirme l'impact (critère du ticket), pas sur la seule suspicion.

## 3. Instrumentation livrée

### #147 (déjà fusionné)

- `jobs.py` : exceptions à code stable (`TINY.TIMEOUT`, `TINY.NATIVE_EXIT` +
  returncode, `TINY.INVALID_JSON`, `TINY.SPAWN_ERROR`, `TINY.EMPTY_TRANSCRIPT`,
  `JOB.INFER_ERROR`) ; `step()` journalise le code + `attempt` et émet un
  événement terminal `JOB.FAILED` distinct à la bascule en `failed`. `stderr`
  natif toujours jeté (`DEVNULL`), jamais `str(exc)`.
- `live.py` : événements `PREVIEW.STARTED`/`STOPPED`/`TIMEOUT`/`ERROR` à codes
  stables au lieu de `return` silencieux ; correctif de reprise (verrou).
- Tests de fault injection : exit 1, SIGKILL, JSON malformé, sortie vide,
  timeout, reprise après inactivité.

### Exposition diagnostic / bundle (présente évolution)

- `jobs._record_error` persiste chaque événement d'erreur dans `runtime`
  (**sans migration de schéma**) : compteur cumulatif `job-error-count:<code>`
  par code stable (retries et échecs terminaux confondus, comme les événements
  du journal) et `job-last-error` (code, tentative, profil, job, horodatage —
  borné, sans texte, sans chemin, sans `str(exc)`).
- `doctor` expose `job_errors` : `by_code` (compteurs), `last` (dernier
  événement) et `failed_tries` (distribution des `tries` des jobs `failed`,
  base courante). Typé dans `DoctorResponse` (champs additifs optionnels).
- Le support bundle (#135/#136) inclut `doctor.json` donc `job_errors`, en
  articulation avec `logs.jsonl` qui porte les événements `JOB.*` détaillés
  (asset, session, tentative, durée).
- Tests dédiés : persistance par code, comptage par tentative jusqu'à l'échec
  terminal (`tries=3`), non-fuite de `str(exc)` (chemin privé, secret) dans
  `runtime` **et dans tout le bundle**, validation du modèle API et exposition
  sur `/api/v1/status`.

## 4. `workers.retry_count` vs `jobs.tries` — différence explicite

- **`jobs.tries`** : nombre de tentatives d'inférence d'un job (colonne `jobs`,
  incrémentée à chaque échec ; la bascule en `failed` est observée à
  `tries=3`). Compteur **par job**, persisté, exposé dans `job_errors.failed_tries`
  et l'API jobs.
- **`workers.retry_count`** (`workers.json`) : compteur de **supervision de la
  boucle** d'un worker (redémarrages de la boucle générale). Il ne concerne ni
  les `tries` des jobs ni les processus Tiny, et ne prouve ni l'absence de
  crash du décodeur ni la santé de la preview Live.
- Ne jamais conclure « pas de crash » à partir de `retry_count=0` : les échecs
  de jobs apparaissent dans `job_errors.by_code` et les événements `JOB.*`.

## 5. Reste à mesurer sur le poste cible (#89) — hors sandbox

1. Geler le contexte : commit Ambient, version, SHA-256 du binaire et des
   modèles Tiny, threads, limites `prlimit`, CPU/RAM, mode import ou direct.
2. Comparer trois chemins sur le même PCM synthétique (parole française
   connue, silence réel, pause interne, début en pleine parole) : appel direct
   du binaire Tiny, `jobs.infer()`, puis `Preview.process()`.
3. Classer chaque cas : succès non vide, silence valide, finale vide sur
   parole, timeout, code retour ou signal natif, JSON invalide, job
   pending/running obsolète, erreur de preview, absence de job.
4. Injecter les pannes réelles (sortie vide, `exit 1`, SIGKILL/SIGSEGV,
   timeout, JSON malformé, file de preview pleine, timeout de 12 s, exception
   du thread, arrêt brutal du worker) et corréler dans le temps avec asset,
   job, session et tentative via le bundle enrichi (#135). Ne publier aucun
   audio ou transcript privé.
5. Décision P0/P1 finale sur reproduction documentée, pas sur suspicion.

## 6. Recommandation

Conserver **P1**. Les faits mesurés montrent des `EMPTY_TRANSCRIPT`
majoritaires (le garde-fou #76 fonctionne et se manifeste) et **zéro**
`JOB.RETRY` — pas des plantages silencieux génériques. La piste VAD/RMS reste à
confirmer sur le poste cible ; l'instrumentation livrée rendra cette mesure
classifiable code par code (`job_errors.by_code`) et tentative par tentative
(`attempt`, `failed_tries`).
