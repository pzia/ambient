# Déplacer les données persistantes Ambient Transcriber

## Prévisualiser

```bash
ambient-transcriber storage-status
ambient-transcriber storage-migrate /nouvelle/racine --dry-run
```

## Exécuter

```bash
ambient-transcriber storage-migrate /nouvelle/racine --yes
```

La commande :

1. mémorise quels services utilisateur sont actifs ;
2. arrête le daemon et l’API concernés ;
3. copie les fichiers persistants ;
4. copie SQLite avec l’API `sqlite3.Connection.backup()` afin d’intégrer correctement un éventuel WAL ;
5. exécute `integrity_check` ;
6. vérifie taille + SHA-256 de chaque fichier hors SQLite ;
7. réécrit les chemins persistés vers les pièces jointes, samples speakers et archives audio ;
8. sauvegarde puis met à jour atomiquement `config.toml` ;
9. redémarre uniquement les services qui étaient actifs.

L’ancienne arborescence est conservée par défaut. Après validation complète, une migration ultérieure peut utiliser `--remove-source`. Les racines source/cible imbriquées sont refusées.

## Audio sur un disque distinct

`storage.retained_audio_path` peut pointer hors de `data_root`. Une migration globale ramène cet audio sous `<nouveau data_root>/retained-audio` et réécrit les chemins SQLite. Après migration, il est possible de redéfinir `retained_audio_path` séparément pour les captures futures.
