# CCR-056 — Persistance de l’état Record / Live au restart

Status: **resolved**  
Requested by: **User**  
Created: **2026-09-09**  
API target: **v1.26.0**  
Backend target: **v1.35.0**  
Breaking requested: **no**  
Priority: **P0**

## 1. Problème observé

Lors d’un restart d’Ambient Transcriber, l’enregistrement est aujourd’hui réactivé par défaut, même s’il était arrêté juste avant le restart.

Ce comportement est indésirable : un restart technique du service ne doit pas modifier l’intention explicite de l’utilisateur concernant :

- l’état **Record** ;
- la préférence **Live transcription**.

## 2. Règle attendue

Le restart doit restaurer exactement l’état runtime précédant l’arrêt :

| Avant restart | Après restart attendu |
|---|---|
| Record ON / Live ON | Record ON / Live ON |
| Record ON / Live OFF | Record ON / Live OFF |
| Record OFF / Live ON | Record OFF / Live ON (préférence conservée, inactive tant que Record OFF) |
| Record OFF / Live OFF | Record OFF / Live OFF |

Le restart ne doit jamais être interprété comme une commande `record start`.

## 3. Persistance

Les deux valeurs doivent être persistées durablement :

```text
recording_enabled
live_transcription_preference
```

Elles doivent survivre :

- à `ambient-transcriber restart` ;
- à un restart systemd user ;
- à un crash du daemon suivi d’un redémarrage ;
- à un reboot de la machine si le stockage runtime persistant est conservé.

Le stockage utilisé doit être atomique et résistant à un fichier partiellement écrit.

## 4. Premier démarrage

Le comportement par défaut ne s’applique qu’en absence totale d’état persisté.

Le backend doit distinguer :

```text
aucun état précédent
```

de :

```text
état précédent explicite = Record OFF
```

Un `false` persisté ne doit jamais être confondu avec une valeur absente.

## 5. Configuration vs état runtime

La configuration peut définir un **défaut initial**, mais ne doit pas écraser l’état runtime persisté à chaque démarrage.

Une modification volontaire du défaut de configuration ne doit prendre effet que :

- lorsqu’aucun état runtime n’existe encore ;
- ou via une action explicite de reset si une telle commande est introduite.

## 6. API / CLI

Le contrat existant reste la référence :

```http
GET /api/v1/capture/state
PATCH /api/v1/capture/state
```

et :

```bash
ambient-transcriber capture-state
ambient-transcriber record start|stop
ambient-transcriber live-transcription on|off
```

Aucun changement cassant n’est nécessaire.

Après restart, `GET /api/v1/capture/state` doit refléter l’état précédent avant toute action utilisateur.

## 7. Tests obligatoires

Couvrir les quatre combinaisons Record/Live :

1. définir l’état ;
2. vérifier `/capture/state` ;
3. arrêter le service ;
4. redémarrer ;
5. vérifier que l’état est strictement identique.

Cas supplémentaires :

- crash non propre ;
- état persistant `recording_enabled=false` ;
- fichier/state absent au tout premier démarrage ;
- restart répété plusieurs fois ;
- `Record OFF / Live ON` : la préférence Live reste `true`, mais `live_transcription_active` reste `false` jusqu’au prochain `record start`.

## 8. Acceptance criteria

- [ ] Un restart ne modifie pas `recording_enabled`.
- [ ] Un restart ne modifie pas `live_transcription_preference`.
- [ ] `Record OFF` reste OFF après restart.
- [ ] `Record ON / Live OFF` reste en mode enregistrement seul.
- [ ] `Record OFF / Live ON` conserve la préférence Live sans activer de capture.
- [ ] Le premier démarrage sans état persisté utilise uniquement le défaut configuré.
- [ ] Les valeurs `false` persistées ne sont jamais traitées comme absentes.
- [ ] Le comportement est couvert par des tests restart/crash.
- [ ] L’API reste additive / compatible.


---

# Backend decision

Status: **resolved**

Released in backend: **1.35.0**  
Contract version: **API 1.26.0**  
SQLite: **v23 unchanged**
