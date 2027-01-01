"""#93 phase 1 : catalogue des modèles, installation explicite avec checksum,
activation de profil. Tests sans réseau (fetcher injecté)."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, model_catalog, store
from ambient.config import Settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def fake_spec(monkeypatch, profile: str, content: bytes):
    """Remplace la spec d'un profil par une version dont le checksum matche
    le contenu factice que le fetcher écrit."""
    spec = model_catalog.CATALOG[profile].model_copy(deep=True)
    spec.files[0].sha256 = hashlib.sha256(content).hexdigest()
    monkeypatch.setitem(model_catalog.CATALOG, profile, spec)

    def fetcher(url, dest):
        assert url == spec.files[0].url
        dest.write_bytes(content)

    monkeypatch.setattr(model_catalog, "_default_fetcher", fetcher)
    return spec


def test_catalog_lists_all_profiles():
    c = client()
    response = c.get("/api/v1/models")
    assert response.status_code == 200
    models = {m["profile"]: m for m in response.json()}
    assert set(models) == {"tiny", "nano", "2b", "small", "turbo", "parakeet"}
    assert models["tiny"]["installable"] is False
    assert models["tiny"]["note"]
    assert models["parakeet"]["installable"] is False
    for p in ("nano", "2b", "small", "turbo"):
        assert models[p]["installable"] is True
        assert models[p]["licence"]
        assert models[p]["files"][0]["name"]
    # tiny est actif par défaut
    assert models["tiny"]["active"] is True
    assert models["nano"]["active"] is False


def test_install_unknown_profile_404():
    c = client()
    assert c.post("/api/v1/models/inconnu/install").status_code == 404
    assert (
        c.put("/api/v1/models/inconnu/active", json={"active": True}).status_code == 404
    )


def test_install_non_downloadable_profile_409():
    c = client()
    assert c.post("/api/v1/models/tiny/install").status_code == 409
    assert c.post("/api/v1/models/parakeet/install").status_code == 409


def test_install_and_activate_nano(monkeypatch):
    content = b"fake nano weights " * 100
    fake_spec(monkeypatch, "nano", content)
    c = client()
    # Installation explicite
    response = c.post("/api/v1/models/nano/install")
    assert response.status_code == 200
    assert response.json()["installed"] is True
    assert response.json()["verified"] is True
    # État : installé + vérifié
    models = {m["profile"]: m for m in c.get("/api/v1/models").json()}
    assert models["nano"]["installed"] is True
    assert models["nano"]["verified"] is True
    assert models["nano"]["files"][0]["sha256_ok"] is True
    # Activation du profil
    response = c.put("/api/v1/models/nano/active", json={"active": True})
    assert response.status_code == 200
    assert response.json()["active"] is True
    with store.db() as d:
        s = Settings.model_validate_json(
            d.execute("select value from config where id=1").fetchone()[0]
        )
        assert "nano" in s.profiles
    # Désactivation
    response = c.put("/api/v1/models/nano/active", json={"active": False})
    assert response.json()["active"] is False
    with store.db() as d:
        s = Settings.model_validate_json(
            d.execute("select value from config where id=1").fetchone()[0]
        )
        assert "nano" not in s.profiles


def test_activate_uninstalled_profile_rejected(monkeypatch):
    content = b"fake turbo weights"
    fake_spec(monkeypatch, "turbo", content)
    c = client()
    # Pas d'installation : l'activation est refusée (actionnable)
    response = c.put("/api/v1/models/turbo/active", json={"active": True})
    assert response.status_code == 409
    with store.db() as d:
        s = Settings.model_validate_json(
            d.execute("select value from config where id=1").fetchone()[0]
        )
        assert "turbo" not in s.profiles


def test_checksum_mismatch_preserves_existing_file(monkeypatch, tmp_path):
    content = b"good weights"
    fake_spec(monkeypatch, "small", content)
    c = client()
    assert c.post("/api/v1/models/small/install").status_code == 200
    final = store.root() / "models" / "small.bin"
    assert final.read_bytes() == content
    # Second téléchargement avec un contenu CORROMPU (checksum ne matche plus)
    def bad_fetcher(url, dest):
        dest.write_bytes(b"corrupted bytes")

    monkeypatch.setattr(model_catalog, "_default_fetcher", bad_fetcher)
    response = c.post("/api/v1/models/small/install")
    assert response.status_code == 409
    # Le fichier existant valide est CONSERVÉ, pas de .new résiduel
    assert final.read_bytes() == content
    assert not (store.root() / "models" / "small.bin.new").exists()


def test_last_active_profile_cannot_be_emptied(monkeypatch):
    content = b"fake 2b weights"
    fake_spec(monkeypatch, "2b", content)
    c = client()
    c.post("/api/v1/models/2b/install")
    c.put("/api/v1/models/2b/active", json={"active": True})
    with store.db() as d:
        s = Settings.model_validate_json(
            d.execute("select value from config where id=1").fetchone()[0]
        )
        assert set(s.profiles) == {"tiny", "2b"}
    # Désactiver tiny puis 2b : tiny est rétabli comme défaut plancher
    c.put("/api/v1/models/tiny/active", json={"active": False})
    response = c.put("/api/v1/models/2b/active", json={"active": False})
    assert response.status_code == 200
    with store.db() as d:
        s = Settings.model_validate_json(
            d.execute("select value from config where id=1").fetchone()[0]
        )
        assert s.profiles == ["tiny"]


# --- #93 phase 3 : la CLI partage les mêmes services métier ---


def run_cli(monkeypatch, capsys, *args):
    from ambient import __main__ as cli

    monkeypatch.setattr("sys.argv", ["ambient", "models", *args])
    cli.main()
    captured = capsys.readouterr()
    return captured.out, captured.err


def test_cli_models_list(monkeypatch, capsys):
    out, _ = run_cli(monkeypatch, capsys, "list")
    for profile in ("tiny", "nano", "2b", "small", "turbo", "parakeet"):
        assert profile in out
    assert "installation CLI" in out  # tiny/parakeet exceptions
    out, _ = run_cli(monkeypatch, capsys, "list", "--json")
    data = json.loads(out)
    assert {m["profile"] for m in data} == {
        "tiny",
        "nano",
        "2b",
        "small",
        "turbo",
        "parakeet",
    }


def test_cli_models_install_and_activate(monkeypatch, capsys):
    content = b"fake cli nano weights"
    fake_spec(monkeypatch, "nano", content)
    out, _ = run_cli(monkeypatch, capsys, "install", "nano")
    assert "installé et checksum vérifié" in out
    out, _ = run_cli(monkeypatch, capsys, "activate", "nano")
    assert "nano : activé" in out
    with store.db() as d:
        s = Settings.model_validate_json(
            d.execute("select value from config where id=1").fetchone()[0]
        )
        assert "nano" in s.profiles
    out, _ = run_cli(monkeypatch, capsys, "deactivate", "nano")
    assert "nano : désactivé" in out


def test_cli_models_install_rejections(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc_info:
        run_cli(monkeypatch, capsys, "install", "tiny")
    assert "pas installable par téléchargement" in str(exc_info.value)
    with pytest.raises(SystemExit) as exc_info:
        run_cli(monkeypatch, capsys, "install", "inconnu")
    assert "Profil inconnu" in str(exc_info.value)
    with pytest.raises(SystemExit) as exc_info:
        run_cli(monkeypatch, capsys, "activate", "inconnu")
    assert "Profil inconnu" in str(exc_info.value)
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, capsys, "install")  # manque le profil
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, capsys, "unknown-sub")
