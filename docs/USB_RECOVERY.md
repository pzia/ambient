# Procédure de récupération — Stockage USB

> Ticket : [#37](https://github.com/pzia/ambient/issues/37)
> Date : 2026-12-30

## Vue d'ensemble

Le stockage USB d'Ambient est sécurisé contre les démontages, remontages, disque plein et interruptions entre copie, fsync, mise à jour SQLite et suppression de la source.

## Mécanismes de sécurité

### 1. Vérification de l'identité du volume

Avant toute écriture sur un volume USB, Ambient vérifie :
- Que le volume est toujours monté (`verify_mount()`)
- Que l'UUID correspond au volume configuré
- Que le chemin de destination est bien sous le point de montage attendu

Si le volume est démonté pendant une écriture, l'opération est annulée avec une erreur `OSError`.

### 2. Suivi d'état persistant des transferts

Chaque transfert vers USB est tracké dans la table `runtime` avec la clé `transfer:<asset_id>` :
- `copying` : copie en cours
- `copied` : copie terminée, en attente de mise à jour SQLite

L'état est persisté dans SQLite et survit aux redémarrages.

### 3. Réconciliation au démarrage

Au démarrage (appel de `maintain()`), `reconcile_transfers()` :
- Nettoie les transferts orphelins (asset inexistant)
- Reprend les transferts `copying` : vérifie le checksum du fichier source, passe à `copied` si valide
- Finalise les transferts `copied` : met à jour SQLite et supprime le fichier local si le volume est monté

### 4. Priorité migration > purge

Si un volume USB est configuré et qu'un asset est en local, Ambient **migre d'abord** vers USB avant toute purge. La purge ne concerne que :
- Les assets déjà sur USB
- Les assets locaux quand aucun USB n'est configuré
- Les assets quand l'USB est démonté (repli local borné)

Cela évite la perte de données : un asset local ancien n'est jamais purgé sans avoir été migré si un USB est disponible.

### 5. Repli local borné

Si le volume USB configuré est démonté :
- Aucun fichier n'est créé dans le dossier local par défaut pour les sessions
- Les écritures USB sont sautées (pas de création dans un mauvais point de montage)
- Les assets locaux sont conservés (pas de purge)

### 6. Protection des sessions épinglées

Les sessions avec `pin=1` ne sont jamais purgées, quel que soit leur âge.

## Scénarios de récupération

### Scénario 1 : Démontage pendant la copie

1. `publish()` détecte le démontage via `verify_mount()` → `OSError`
2. L'état de transfert reste à `copying`
3. Au redémarrage, `reconcile_transfers()` vérifie le checksum du fichier source
4. Si valide → passe à `copied`, puis finalise quand le volume est remonté
5. Si invalide → nettoie l'état et réessaie depuis zero

### Scénario 2 : Coupure entre copie et mise à jour SQLite

1. Fichier copié sur USB, état = `copied`
2. Coupure avant `update assets set volume=?`
3. Au redémarrage, `reconcile_transfers()` voit l'état `copied`
4. Si volume monté → met à jour SQLite, supprime le fichier local, nettoie l'état
5. Si volume démonté → garde l'état pour reprise ultérieure

### Scénario 3 : Disque plein pendant la copie

1. `publish()` lève `OSError("No space left on device")`
2. L'état de transfert reste à `copying`
3. L'asset reste en volume local (pas de purge car migration prioritaire)
4. Quand de l'espace est libéré, le prochain `maintain()` reprend la migration

### Scénario 4 : Remontage avec un autre UUID

1. Le volume configuré a un UUID `ABC`
2. Un autre volume avec UUID `XYZ` est monté au même point
3. `verify_mount("ABC")` retourne `False` (UUID ne correspond pas)
4. Aucune écriture n'est effectuée sur le mauvais volume
5. L'administrateur doit reconfigurer le volume USB dans les réglages

## Commandes de diagnostic

```bash
# Vérifier l'état des transferts en cours
sqlite3 ~/.local/share/ambient/hot/db "select key,value from runtime where key like 'transfer:%'"

# Vérifier les volumes montés
lsblk -J -l -o UUID,MOUNTPOINT,FSTYPE

# Vérifier les assets par volume
sqlite3 ~/.local/share/ambient/hot/db "select volume,count(*) from assets group by volume"
```

## Tests

Les tests sont dans `tests/test_archive_usb.py` et couvrent :
- Détection de démontage (`verify_mount`, `folder`, `publish`, `finish_purge`)
- Persistance de l'état des transferts
- Réconciliation des transferts interrompus
- Migration USB quand le volume est monté
- Absence d'écriture quand le volume est démonté
- Protection des sessions épinglées
- Simulation de disque plein

Exécution :
```bash
uv run pytest tests/test_archive_usb.py -v
```

## Limites

- Les tests utilisent des volumes simulés (monkeypatch de `volumes()`), pas de matériel réel
- La validation matérielle réelle (démontage physique, hotplug) reste à effectuer sur poste Ubuntu 26.04
- La procédure de récupération n'a pas été testée avec une coupure de courant réelle
