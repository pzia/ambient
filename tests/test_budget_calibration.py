"""Tests de la calibration des budgets (#92, phase code sans migration) :
backlog de la file STT et profils bornés proposés, exposés par doctor.

Limites documentées :
- L'âge du plus ancien job nécessite un suivi `jobs.created` (schéma v2 avec
  migration au démarrage et validateur de déploiement à mettre à jour) —
  chantier schema dédié, non livrée ici.
- La calibration matérielle (mesures de retour à Tiny, pertes audio, RSS/CPU
  réels, latences p95) reste à faire sur le poste cible (#89) et n'est pas
  simulée ici.
"""

import pytest

from ambient import jobs, store
from ambient.diagnostics import doctor


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def test_backlog_seconds():
    with store.db(True) as d:
        d.execute("insert into sessions(id) values(1)")
        d.execute("insert into assets(id,sid,ms) values('a',1,3000)")
        d.execute("insert into assets(id,sid,ms) values('b',1,2000)")
        d.execute("insert into assets(id,sid,ms) values('c',1,9000)")
        d.execute("insert into jobs(asset,profile,state) values('a','tiny','pending')")
        d.execute("insert into jobs(asset,profile,state) values('b','nano','running')")
        # Completed et cancelling exclus/inclus selon la définition.
        d.execute("insert into jobs(asset,profile,state) values('c','2b','completed')")
    assert jobs.backlog_seconds() == pytest.approx(5.0)  # 3000 + 2000 ms
    with store.db(True) as d:
        d.execute("update jobs set state='completed'")
    assert jobs.backlog_seconds() == 0


def test_suggest_profiles_bounded(monkeypatch):
    monkeypatch.setattr(jobs, "heavy", lambda: False)
    assert jobs.suggest_profiles() == ["tiny"]  # batterie/charge : Tiny seulement
    monkeypatch.setattr(jobs, "heavy", lambda: True)

    def mem(gib):
        return lambda: type("M", (), {"total": gib * 1024**3})()

    monkeypatch.setattr(jobs.psutil, "virtual_memory", mem(4))
    assert jobs.suggest_profiles() == ["tiny"]
    monkeypatch.setattr(jobs.psutil, "virtual_memory", mem(8))
    assert jobs.suggest_profiles() == ["tiny", "nano"]
    monkeypatch.setattr(jobs.psutil, "virtual_memory", mem(16))
    assert jobs.suggest_profiles() == ["tiny", "nano", "2b"]


def test_doctor_exposes_budget_metrics():
    report = doctor()
    assert report["backlog_seconds"] == 0
    assert isinstance(report["suggested_profiles"], list)
    assert report["suggested_profiles"][0] == "tiny"
