# Audit de sécurité — Historique Git et artefacts publics

> Ticket : [#40](https://github.com/pzia/ambient/issues/40)
> Date : 2026-12-30
> Branche : `vibe/audit-securite-*`

## Méthode de scan

L'audit couvre l'intégralité de l'historique Git accessible (43 commits, toutes branches) et les artefacts de release GitHub. Les patterns recherchés :

### Secrets et credentials

- Clés API : `api_key`, `apikey`, `api-key` suivis de valeurs ≥ 20 caractères
- Tokens GitHub : `ghp_[a-zA-Z0-9]{36}`, `github_pat_[a-zA-Z0-9_]{82}`
- Tokens AWS : `AKIA[A-Z0-9]{16}`
- Tokens Slack : `xox[baprs]-[a-zA-Z0-9-]{10,}`
- Tokens OpenAI : `sk-[a-zA-Z0-9]{20,}`
- Mots de passe : `password`/`passwd`/`pwd` suivis de valeurs non factices
- Clés privées : en-têtes `BEGIN RSA PRIVATE KEY`, `BEGIN OPENSSH PRIVATE KEY`, etc.
- Fichiers : `.env` (hors `.env.example`), `.pem`, `.key`, `id_rsa`, `id_ed25519`, `credentials`, `secrets`

### URLs avec credentials

- Patterns `https://user:pass@host`, `jdbc:`, `mongodb://`, `postgres://`, `mysql://`, `redis://` avec authentification

### Données sensibles

- Fichiers audio : `.wav`, `.mp3`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.opus`
- Bases de données : `.sqlite`, `.sqlite3`, `.db`, `.db3`
- Poids de modèles : `.onnx`, `.pt`, `.pth`, `.bin`, `.safetensors`, `.gguf`, `.tflite`, `.h5`, `.keras`, `.pb`
- Documents bureautiques : `.docx`, `.doc`, `.pdf`, `.xls`, `.xlsx`, `.ppt`, `.pptx`, `.odt`, `.ods`, `.odp`, `.rtf`
- Chemins personnels : `/home/<user>`, `/Users/<user>`, `C:\Users\<user>` (hors exemples et tests)

### Artefacts de release

- Releases GitHub via `gh release list`
- Tags Git via `git tag -l`

## Résultats

### Secrets : ✅ Aucun détecté

| Pattern | Occurrences | Statut |
|---------|-------------|--------|
| Clés API | 0 | ✅ |
| Tokens GitHub | 0 | ✅ |
| Tokens AWS | 0 | ✅ |
| Tokens Slack | 0 | ✅ |
| Tokens OpenAI | 0 | ✅ |
| Mots de passe | 0 | ✅ |
| Clés privées | 0 | ✅ |
| Fichiers `.env` réels | 0 | ✅ |
| Fichiers `.pem`/`.key` | 0 | ✅ |
| URLs avec credentials | 0 | ✅ |

### Fichiers `.env.example` (legacy/)

Les fichiers suivants existent dans `legacy/sttloop-v0.4.4/` mais contiennent uniquement des **valeurs factices** :

- `.env.albert.example` : `ALBERT_API_KEY=change-me`
- `.env.example` : valeurs d'exemple génériques
- `.env.generic.example` : valeurs d'exemple génériques
- `.env.voxtral.example` : valeurs d'exemple génériques

### Données sensibles : ✅ Aucun détecté

| Type | Occurrences | Statut |
|------|-------------|--------|
| Fichiers audio | 0 | ✅ |
| Bases SQLite | 0 | ✅ |
| Poids de modèles | 0 | ✅ |
| Documents bureautiques | 0 | ✅ |
| Chemins personnels réels | 0 | ✅ |

### Artefacts de release : ✅ Aucun

- Releases GitHub : aucune
- Tags Git : aucun

## Conclusion

**Sévérité globale : INFO (aucun problème détecté)**

L'historique Git complet (43 commits) et les artefacts de release sont propres. Aucun secret, audio, transcript réel, poids de modèle ou donnée sensible n'a été détecté.

### Recommandations

1. **Maintien** : poursuivre les scans périodiques avant chaque release
2. **Pré-commit** : envisager l'ajout d'un hook `detect-secrets` ou `gitleaks` en CI
3. **Legacy** : les fichiers `.env.example` dans `legacy/` sont acceptables car ils contiennent des valeurs factices, mais pourraient être supprimés si le répertoire legacy est un jour purgé

### Tickets de suivi

Aucun ticket de correction nécessaire. Aucun secret n'a été trouvé.

## Commandes de reproduction

```bash
# Compter les commits
 git log --all --format="%H" | wc -l

# Chercher des patterns de secrets
 git log --all -p | grep -iE "(api[_-]?key|secret|token|password|AKIA|ghp_|sk-)"

# Chercher des fichiers sensibles
 git log --all --name-only --format="" | sort -u | grep -iE "\.(env|pem|key|wav|mp3|sqlite|db|onnx)$"

# Lister les releases
 gh release list --repo pzia/ambient
```
