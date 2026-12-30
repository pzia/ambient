# CCR-039 — Réinitialisation globale de l’apprentissage locuteur

Status: **resolved**  
Requested by: UI  
Created: 2026-09-07  
API target: **v1.20.0**  
Breaking requested: no  
Priority: P1

## 1. UX need

L’utilisateur doit pouvoir repartir de zéro pour la **reconnaissance acoustique des locuteurs** lorsqu’un historique d’empreintes est devenu incohérent, pollué ou simplement indésirable, sans devoir supprimer les sessions ni perdre les noms de personnes confirmés manuellement.

Le comportement par défaut attendu est volontairement conservateur :

- oublier les empreintes et apprentissages acoustiques existants ;
- conserver les profils globaux et leurs noms (`display_name`) ;
- conserver les décisions humaines explicites d’identité ;
- conserver les sessions, transcripts, documents/PJ et archives audio ;
- empêcher les anciennes preuves acoustiques de ré-alimenter silencieusement le nouvel apprentissage après le reset.

Un second mode, explicitement plus destructeur, doit permettre de **réinitialiser également les identités** afin de retrouver un état comparable à une installation sans profils speaker connus.

## 2. User story

> En tant qu’utilisateur, je veux pouvoir effacer l’apprentissage acoustique global des locuteurs tout en gardant par défaut les noms que j’ai confirmés, afin que la reconnaissance recommence à apprendre uniquement à partir de nouvelles observations fiables.

> Si je choisis volontairement une réinitialisation complète, je veux également oublier les identités et associations globales, sans supprimer le texte, l’audio ou les documents de mes sessions.

## 3. Current limitation

L’API 1.19 expose déjà :

- `GET /api/v1/speaker-recognition/status` ;
- `POST /api/v1/speaker-recognition/reindex` ;
- `GET /api/v1/speaker-prune-candidates` ;
- `POST /api/v1/speaker-prune` ;
- les opérations de désidentification et réaffectation ciblées.

Ces capacités ne répondent pas au besoin global :

- `speaker-prune` protège les profils nommés/confirmés et transforme des embeddings historiques récupérables en observations ; il s’agit d’un nettoyage de profils parasites, pas d’un oubli acoustique global ;
- `speaker-recognition/reindex` recrée au contraire les embeddings depuis les samples persistants ;
- les opérations de désidentification actuelles portent sur une session, un cluster ou un profil précis et ne constituent pas une frontière globale de nouvel apprentissage.

L’UI ne doit donc pas simuler ce reset en orchestrant une succession de suppressions locales : la sémantique doit être atomique et définie par le backend.

## 4. Requested information / capability

Le backend doit fournir une opération globale de réinitialisation avec **deux scopes explicitement distincts**.

### Scope `acoustic` — défaut recommandé

Réinitialise l’apprentissage speaker tout en conservant l’identité humaine :

- conserver les profils speaker globaux et leurs `display_name` ;
- conserver les associations explicitement confirmées par l’utilisateur ;
- invalider/supprimer les embeddings acoustiques utilisés pour la reconnaissance ;
- invalider/supprimer les observations acoustiques dérivées utilisées pour la reconnaissance ;
- réinitialiser les index, caches et calibrations dépendant de ces preuves ;
- conserver les samples/audio historiques pour audit ou préécoute, **mais ils ne doivent plus pouvoir réentraîner ou reconstituer automatiquement l’ancien apprentissage** après le reset ;
- seules de nouvelles observations postérieures au reset, ou une action utilisateur explicitement prévue par un futur contrat, peuvent alimenter le nouvel apprentissage.

Le backend peut implémenter cette frontière par suppression physique, génération/epoch d’apprentissage, tombstones ou toute autre stratégie, mais la sémantique observable ci-dessus est normative pour le besoin.

### Scope `full` — action destructive explicite

Inclut tout le scope `acoustic`, puis oublie également l’identité globale :

- retirer/désactiver les profils speaker actifs et leurs noms comme identités disponibles ;
- retirer les associations profil ↔ speakers/clusters de session ;
- les speakers de session redeviennent non identifiés sans modifier le texte prononcé ;
- ne supprimer ni sessions, ni transcript textuel, ni audio, ni documents/PJ, ni batch transcripts ;
- conserver l’audit technique nécessaire à la traçabilité selon la politique backend, mais aucun élément d’audit ne doit redevenir une preuve active de reconnaissance sans action explicite.

## 5. Proposed contract (optional)

Cette section est une proposition UI ; la Contract Release backend reste seule normative après résolution.

### Request

```http
POST /api/v1/speaker-recognition/reset
Content-Type: application/json
```

Prévisualisation obligatoire :

```json
{
  "scope": "acoustic",
  "dry_run": true
}
```

Exécution après confirmation :

```json
{
  "scope": "acoustic",
  "dry_run": false
}
```

`scope` :

- `acoustic` — valeur recommandée/par défaut ;
- `full` — réinitialisation acoustique + identités.

L’absence de `dry_run` devrait être traitée comme `true` ou refusée ; le contrat final doit empêcher une destruction involontaire par omission.

### Response proposée

```json
{
  "scope": "acoustic",
  "dry_run": true,
  "profiles_preserved": 14,
  "profiles_removed": 0,
  "assignments_removed": 0,
  "embeddings_invalidated": 486,
  "observations_invalidated": 731,
  "samples_retained": 214,
  "samples_excluded_from_learning": 214,
  "calibrations_reset": 2,
  "restart_required": false,
  "restart_components": []
}
```

Pour `scope=full`, `profiles_removed` et `assignments_removed` doivent permettre à l’utilisateur de comprendre précisément l’impact avant confirmation.

Les noms exacts des compteurs restent à arbitrer par le backend ; le contrat final doit toutefois exposer assez d’information pour que le dry-run et le résultat réel soient compréhensibles sans déduire l’impact depuis la base de données.

### Expected errors proposés

```text
400 invalid_speaker_reset_scope
409 speaker_recognition_reset_busy
409 speaker_recognition_reset_not_safe
```

Le backend peut choisir d’autres codes normalisés. Une opération active de reindex/maintenance speaker ne doit pas conduire à un état partiellement réinitialisé.

## 6. UX expectations

Surface recommandée : **Interlocuteurs → Maintenance → Réinitialisation de l’apprentissage**.

Parcours `acoustic` :

1. expliquer clairement « conserver les noms, oublier les empreintes » ;
2. exécuter obligatoirement un dry-run ;
3. afficher les compteurs d’impact ;
4. demander confirmation explicite ;
5. exécuter avec `dry_run=false` ;
6. rafraîchir Interlocuteurs et Status → reconnaissance speaker ;
7. afficher `restart_required` / `restart_components` si le backend les publie.

Parcours `full` :

- action secondaire distincte, jamais pré-sélectionnée ;
- avertissement fort indiquant que les identités/profils seront oubliés ;
- dry-run obligatoire ;
- confirmation renforcée (par exemple saisie d’un mot de confirmation) ;
- aucun raccourci depuis un bouton de maintenance courante.

L’UI ne doit jamais présenter `reindex` comme une manière de « repartir de zéro » : un reindex des anciennes preuves serait précisément contraire au besoin après un reset acoustique.

## 7. Acceptance criteria

- [ ] API additive et capability-gated ; une UI 1.19 continue de fonctionner sans la route.
- [ ] `scope=acoustic` conserve profils/noms et décisions humaines explicites.
- [ ] `scope=acoustic` invalide toutes les preuves acoustiques antérieures qui influencent la reconnaissance.
- [ ] Les samples historiques peuvent rester consultables, mais ne sont pas automatiquement réinjectés dans l’apprentissage après reset.
- [ ] Un `reindex` standard ne doit pas reconstruire silencieusement l’état acoustique pré-reset à partir de samples antérieurs.
- [ ] De nouvelles observations peuvent recommencer l’apprentissage après la frontière de reset.
- [ ] `scope=full` oublie également les identités/associations actives.
- [ ] Aucun scope ne supprime le texte des transcripts, l’audio de session, les documents/PJ ou les batch transcripts.
- [ ] Le dry-run précède toujours la mutation réelle dans le parcours UI.
- [ ] Le dry-run expose des compteurs suffisants pour comprendre l’impact exact.
- [ ] L’opération réelle est atomique ou échoue sans laisser un état partiel observable.
- [ ] Le résultat expose explicitement un éventuel besoin de restart.
- [ ] Après succès, l’état de reconnaissance et les profils/assignations visibles sont rafraîchis.

## 8. Compatibility

Évolution additive. Aucun endpoint existant ne change de sémantique.

Une UI qui ne connaît pas CCR-039 continue d’utiliser prune/reindex/désidentification comme auparavant. Une UI compatible n’affiche l’action de reset que si l’opération est publiée dans le catalogue OpenAPI runtime.

## 9. Performance / volume assumptions

Le reset peut concerner plusieurs milliers d’embeddings/observations. Le backend doit éviter un état partiel si la mutation est longue.

Si une exécution synchrone ne peut pas respecter les timeouts HTTP usuels, le contrat final peut choisir un job asynchrone, à condition d’exposer un état déterministe et de préserver le parcours `dry-run → confirmation → exécution`.

## 10. Open questions

- Le backend préfère-t-il une frontière logique (`learning_generation` / epoch) à une suppression physique des anciennes preuves ?
- Un restart du daemon de reconnaissance est-il nécessaire après reset, ou l’index peut-il être invalidé à chaud ?
- En `full`, les profils sont-ils supprimés, archivés ou rendus inactifs pour préserver l’audit ?
- Faut-il autoriser plus tard une action explicite permettant de réutiliser certains samples pré-reset, ou la frontière doit-elle être irréversible pour l’apprentissage ?
- Quels jobs speaker (reindex, benchmark, rematch) doivent bloquer temporairement le reset ?

---

---

# Backend decision

Status: resolved

## Decision

Acceptée en backend 1.29.0 / API 1.20.0. Le backend introduit une **génération d’apprentissage** persistante. Un reset avance cette génération ; les embeddings, observations et samples plus anciens restent auditables lorsque nécessaire mais deviennent inéligibles à la reconnaissance et au `reindex` standard. Cette frontière empêche la reconstruction silencieuse de l’état acoustique pré-reset.

`scope=acoustic` conserve les profils, noms et affectations humaines. `scope=full` avance également la génération puis retire les affectations actives et rend les profils globaux antérieurs inactifs (`status=reset`, nom retiré de l’identité active), sans toucher au texte, à l’audio, aux documents/PJ ou aux batch transcripts.

La mutation est transactionnelle. Le dry-run est `true` par défaut et expose les compteurs d’impact. L’index est invalidé à chaud : aucun restart n’est requis.

## Final contract

- `POST /api/v1/speaker-recognition/reset`.
- Corps : `{ "scope": "acoustic" | "full", "dry_run": boolean }`, avec `acoustic` et `dry_run=true` par défaut.
- La réponse expose `generation_before`, `generation_after`, profils/affectations impactés, embeddings/observations invalidés, samples conservés/exclus, calibrations/aliases réinitialisés et l’état de restart.
- `GET /api/v1/speaker-recognition/status` expose `learning_generation`, `historical_samples_excluded` et un résumé `last_reset`.

## Contract version

API **1.20.0**. SQLite **v20**.

## Released in backend

Ambient Transcriber **1.29.0**.
