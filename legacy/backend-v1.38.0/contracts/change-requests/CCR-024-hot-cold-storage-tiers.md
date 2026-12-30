# CCR-024 — Séparer stockage de travail chaud et archives audio

Status: resolved  
Created: 2026-09-03  
Resolved in: Ambient 1.22.0 / API 1.14.0  
Priority: P0  
Breaking: no

## Need

Permettre d'utiliser le SSD local pour la base SQLite, les fichiers temporaires, le staging audio et les modèles, tout en conservant les gros WAV historiques sur un volume d'archive lent/USB.

## Delivered

Nouvelles clés `[storage]` :

- `hot_root` : racine de travail rapide ;
- `archive_root` : racine gros volume ;
- `retained_audio_staging_path` : écriture live des WAV sur le stockage chaud ;
- `archive_on_close` : si `true`, un WAV clos est déplacé vers `retained_audio_path` et la DB est réécrite avec son chemin final.

Quand `hot_root` / `archive_root` sont présents et que les chemins explicites sont absents :

- DB + event log dérivent de `hot_root` ;
- `retained_audio_path` dérive d'`archive_root` ;
- staging dérive de `hot_root`.

L'échec d'un déplacement vers l'archive ne détruit jamais le fichier staging : la DB continue de pointer vers la copie chaude.

`GET /api/v1/storage` expose les deux tiers et le staging.

## Acceptance

1. Le traitement live peut continuer sur SSD même si les archives sont sur USB.
2. Un WAV en cours d'enregistrement n'est pas écrit directement sur l'USB lorsque `archive_on_close=true`.
3. Après fermeture réussie, l'archive est disponible sur le volume froid et le chemin DB est cohérent.
4. Si le volume froid est indisponible, le WAV chaud reste exploitable.
5. La configuration historique `data_root` seule reste compatible.
