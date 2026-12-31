"""Tests de la politique de priorité multi-profils (#104) et du refus des
hash placeholder.

Vérifie que la réconciliation suit une politique explicite indépendante de
l'ordre d'arrivée : Nano ne peut pas écraser Turbo ou 2B, Turbo (référence
qualité) peut remplacer Nano, et aucun placeholder de hash ne valide un profil.
"""

import hashlib

import pytest

from ambient import core, jobs, store
from ambient.config import PROFILE_PRIORITY


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def make_asset_with_job(d, sid, asset, profile, result):
    d.execute(
        "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
        (asset, sid, "mic", 0, 1000, "x" * 64),
    )
    d.execute(
        "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
        (asset, profile, "completed", result),
    )


def test_priority_order_is_explicit():
    """La politique est déclarée pour tous les profils (#104)."""
    assert PROFILE_PRIORITY["turbo"] > PROFILE_PRIORITY["nano"]
    assert PROFILE_PRIORITY["nano"] > PROFILE_PRIORITY["tiny"]
    assert PROFILE_PRIORITY["2b"] > PROFILE_PRIORITY["nano"]
    for p in ("tiny", "nano", "2b", "small", "turbo", "parakeet"):
        assert p in PROFILE_PRIORITY


def test_reconcile_nano_cannot_replace_turbo():
    """Nano (priorité 4) ne peut pas écraser Turbo (priorité 6), quel que
    soit l'ordre d'arrivée (#104)."""
    with store.db(True) as d:
        sid = core.create(d)
        make_asset_with_job(d, sid, "a", "turbo", "turbo")
        core.reconcile(d, sid, "a", "turbo", "turbo")
        body_turbo = core.session(d, sid)["body"]
        core.reconcile(d, sid, "a", "nano", "nano")
        assert core.session(d, sid)["body"] == body_turbo


def test_reconcile_nano_cannot_replace_2b():
    """Nano ne peut pas écraser 2B (règle existante conservée par la politique)."""
    with store.db(True) as d:
        sid = core.create(d)
        make_asset_with_job(d, sid, "a", "2b", "2b")
        core.reconcile(d, sid, "a", "2b", "2b")
        body_2b = core.session(d, sid)["body"]
        core.reconcile(d, sid, "a", "nano", "nano")
        assert core.session(d, sid)["body"] == body_2b


def test_reconcile_tiny_cannot_replace_other():
    """Tiny ne remplace pas un profil déjà completed (règle existante)."""
    with store.db(True) as d:
        sid = core.create(d)
        make_asset_with_job(d, sid, "a", "nano", "nano")
        core.reconcile(d, sid, "a", "nano", "nano")
        body_nano = core.session(d, sid)["body"]
        core.reconcile(d, sid, "a", "tiny", "tiny")
        assert core.session(d, sid)["body"] == body_nano


def test_available_rejects_placeholder_hash(tmp_path, monkeypatch):
    """#104 : aucun hash placeholder ne permet d'annoncer un profil disponible."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    models = store.root() / "models"
    models.mkdir(exist_ok=True)
    (models / "small.bin").write_bytes(b"fixture")
    cli = models / "crispasr"
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o700)
    # Un hash placeholder ne valide jamais un profil, binaire présent ou non.
    monkeypatch.setitem(jobs.HASH, "small.bin", "0" * 64)
    assert not jobs.available("small", deep=True)
    # Avec le hash correct de la fixture, le profil devient disponible.
    monkeypatch.setitem(jobs.HASH, "small.bin", hashlib.sha256(b"fixture").hexdigest())
    assert jobs.available("small", deep=True)
