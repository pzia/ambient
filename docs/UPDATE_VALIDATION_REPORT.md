# Rapport de validation — Updater isolé (ticket #38)

> Ticket : [#38](https://github.com/pzia/ambient/issues/38)
> Date : 2026-12-30
> Branche : `vibe/updater-validation-*`

## Résumé

Tests d'update complet dans un environnement isolé avec racines XDG isolées, releases factices (archives tar.gz) et schémas SQLite factices. Aucune donnée utilisateur réelle, aucune mise à jour du poste réel.

## Tests exécutés

Fichier : `tests/test_update_isolated.py` — **21 tests, tous passés**

### Switch et atomicité

| Test | Description | Statut |
|------|-------------|--------|
| `test_update_switch_between_releases` | Update d'une release à une autre + rollback | ✅ |
| `test_switch_is_atomic` | Switch atomique (symlink + replace + fsync) | ✅ |

### Journal et récupération

| Test | Description | Statut |
|------|-------------|--------|
| `test_journal_and_recover_during_staging` | Interruption pendant staging → recover() nettoie | ✅ |
| `test_journal_and_recover_during_activation` | Interruption pendant activation → restaure ancienne release | ✅ |
| `test_recover_rejects_invalid_journal` | Journal invalide rejeté | ✅ |
| `test_recover_rejects_symlink_stage` | Stage symlink rejeté | ✅ |
| `test_complete_clears_journal` | complete() efface le journal | ✅ |
| `test_prepare_creates_stage_and_journal` | prepare() crée stage + journal | ✅ |

### Validation d'archives

| Test | Description | Statut |
|------|-------------|--------|
| `test_unpack_validates_checksum` | Empreinte SHA256 vérifiée | ✅ |
| `test_unpack_rejects_path_traversal` | Path traversal (`../../../`) rejeté | ✅ |
| `test_unpack_rejects_absolute_path` | Chemin absolu (`/etc/passwd`) rejeté | ✅ |

### Schémas SQLite

| Test | Description | Statut |
|------|-------------|--------|
| `test_schema_version_compatible_update` | user_version=1 compatible | ✅ |
| `test_schema_version_incompatible_update_rejected` | user_version=2 rejeté (attendu 1) | ✅ |
| `test_snapshot_before_schema_check` | Snapshot SQLite créé avant check | ✅ |

### Rollback et préservation des données

| Test | Description | Statut |
|------|-------------|--------|
| `test_data_preserved_after_rollback` | Données factices conservées après rollback | ✅ |
| `test_interruption_before_switch_restores_safe_state` | Interruption avant switch → état sûr | ✅ |
| `test_interruption_after_switch_restores_old_release` | Interruption après switch → rollback | ✅ |

### Services systemd

| Test | Description | Statut |
|------|-------------|--------|
| `test_systemd_units_checked_if_available` | Services vérifiés si systemd disponible (mock) | ✅ |
| `test_activate_rollback_on_check_failure` | Rollback si check API échoue | ✅ |
| `test_activate_rollback_on_system_failure` | Rollback si systemd échoue | ✅ |
| `test_applet_unit_preserved_after_rollback` | Unit file applet préservé après rollback | ✅ |

## Commandes d'exécution

```bash
uv run pytest tests/test_update_isolated.py -v     # 21 passed
uv run pytest tests/                                 # 221 passed (suite complète)
uv run ruff check tests/test_update_isolated.py      # OK
uv run mypy ambient/update.py                        # OK
```

## Validations NON exécutées (matérielles)

Les éléments suivants nécessitent un poste Ubuntu 26.04 réel et ne sont **pas validés** :

- [ ] Update avec une **vraie release GitHub** (archive signée, attestation `gh attestation`)
- [ ] Vérification systemd **réelle** (services utilisateur démarrés/arrêtés)
- [ ] Reprise après **coupure de courant réelle** pendant staging/snapshot/bascule
- [ ] Migration interschémas avec **vraies migrations** (user_version > 1)
- [ ] Test sur matérielle Ubuntu 26.04 x86_64 (le code exige cette plateforme)

## Méthode

- **Racines XDG isolées** : `HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME` pointent vers des répertoires temporaires
- **Releases factices** : archives tar.gz construites à la volée avec `pyproject.toml`, `launcher`, `frontend/dist/index.html`
- **Schémas SQLite factices** : bases créées avec `pragma user_version` controlada
- **Systemd mocké** : `update.system` et `update.sp.run` sont monkeypatchés pour éviter d'appeler le vrai systemctl
- **Aucune donnée réelle** : toutes les données sont factices (sessions de test, config vide)

## Critères d'acceptation

- [x] Un update d'une release à une autre fonctionne dans l'isolat
- [x] Les migrations interschémas testées sont rejouables et réversibles (user_version 1 ↔ rollback)
- [x] Une interruption à chaque étape restaure un état sûr ou conserve un snapshot explicite
- [x] Les services et données factices sont conservés après rollback
- [x] Les validations non exécutées sont clairement listées
