"""Tests du regroupement des extraits courts pour Nano (#75).

Faux crispasr et WAV synthétiques, sans réseau. Couvre la détection des
groupes (session, source, gap 2 s, durée 30 s), la concaténation, la
distribution des mots sans doublon, le repli individuel et l'échec.
"""

import hashlib
import json
import uuid
import wave

import pytest

from ambient import api, audio, core, jobs, nano_group, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)


@pytest.fixture
def nano_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    models = store.root() / "models"
    models.mkdir(exist_ok=True)
    (models / "nano.gguf").write_bytes(b"fixture")
    monkeypatch.setitem(jobs.HASH, "nano.gguf", hashlib.sha256(b"fixture").hexdigest())
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    cli = models / "crispasr"
    cli.write_text(
        """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv
sys.stdin.buffer.read()
out = Path(args[args.index('-of') + 1])
case = os.environ.get('NANO_GROUP_TEST', 'ok')
if case == 'error':
    sys.exit(2)
if case == 'empty':
    text, events = '  ', []
else:
    text = 'bonjour monde'
    events = [{'text': text, 'words': [
        {'text': 'bonjour', 'offsets': {'from': 0, 'to': 1000}},
        {'text': 'monde', 'offsets': {'from': 6000, 'to': 7000}}]}]
out.with_suffix('.txt').write_text(text)
out.with_suffix('.json').write_text(json.dumps({'transcription': events}))
"""
    )
    cli.chmod(0o700)
    api.configure(Settings(profiles=["nano"], idle_seconds=0))
    with store.db(True) as d:
        sid = core.create(d, "test")
    return sid


def make_clip(sid, start, ms=5000, source="mic"):
    """Crée un clip WAV de `ms` ms via audio.save (job Nano pending)."""
    pcm = SPEECH * (ms // 40)
    aid = uuid.uuid4().hex
    audio.save(pcm, source, start, sid=sid, aid=aid)
    return aid


def test_pending_groups_detects_compatible_assets(nano_env):
    sid = nano_env
    make_clip(sid, 0)
    make_clip(sid, 5.5)  # gap 0,5 s <= 2 s
    with store.db() as d:
        groups = nano_group.pending_groups(d)
    assert len(groups) == 1
    assert len(groups[0]) == 2


def test_pending_groups_rejects_long_gap(nano_env):
    sid = nano_env
    make_clip(sid, 0)
    make_clip(sid, 10)  # gap 5 s > 2 s
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_pending_groups_rejects_different_sessions(nano_env):
    sid = nano_env
    make_clip(sid, 0)
    with store.db(True) as d:
        other = core.create(d, "autre")
    make_clip(other, 1)
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_pending_groups_rejects_different_sources(nano_env):
    sid = nano_env
    make_clip(sid, 0, source="mic")
    make_clip(sid, 1, source="line")
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_pending_groups_rejects_too_long_total(nano_env):
    sid = nano_env
    make_clip(sid, 0, ms=20_000)
    make_clip(sid, 20.5, ms=20_000)  # span 40,5 s > 30 s
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_pending_groups_ignores_single_asset(nano_env):
    sid = nano_env
    make_clip(sid, 0)
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_group_step_distributes_words_without_duplicates(nano_env, monkeypatch):
    """Cycle complet : groupe concaténé, transcrit, mots rattachés aux
    extraits originaux selon leurs offsets, WAV originaux conservés."""
    sid = nano_env
    monkeypatch.setenv("NANO_GROUP_TEST", "ok")
    aid1 = make_clip(sid, 0)  # plage groupe [0, 5000]
    aid2 = make_clip(sid, 5.5)  # plage groupe [5000, 10000]
    assert jobs.step()
    with store.db() as d:
        jobs_rows = d.execute(
            "select * from jobs where profile='nano' order by id"
        ).fetchall()
        by_asset = {r["asset"]: r for r in jobs_rows}
        # Les deux extraits originaux sont complétés avec leurs portions.
        assert by_asset[aid1]["state"] == "completed"
        assert by_asset[aid1]["result"] == "bonjour"
        assert by_asset[aid2]["state"] == "completed"
        assert by_asset[aid2]["result"] == "monde"
        events1 = json.loads(by_asset[aid1]["events"])
        assert events1[0]["words"][0]["offsets"] == {"from": 0, "to": 1000}
        events2 = json.loads(by_asset[aid2]["events"])
        assert events2[0]["words"][0]["offsets"] == {"from": 1000, "to": 2000}
        # Le job groupé conserve la trace sans doublon de propagation.
        grouped = [r for a, r in by_asset.items() if a not in (aid1, aid2)]
        assert len(grouped) == 1
        assert grouped[0]["result"] == "bonjour monde"
        # Les WAV originaux sont conservés intacts.
        for aid in (aid1, aid2):
            with wave.open(str(store.root() / "hot" / aid), "rb") as w:
                assert w.getnframes() > 0
        # La session reçoit les deux portions, pas le texte groupé.
        body = core.session(d, sid)["body"]
        assert "bonjour" in body and "monde" in body
        assert body.count("bonjour") == 1 and body.count("monde") == 1


def test_group_failure_retries_originals_and_cleans_up(nano_env, monkeypatch):
    """Si l'inférence groupée échoue, les jobs originaux retournent pending
    avec tries incrémenté et l'asset technique est supprimé."""
    sid = nano_env
    monkeypatch.setenv("NANO_GROUP_TEST", "error")
    make_clip(sid, 0)
    make_clip(sid, 5.5)
    with store.db() as d:
        assets_before = d.execute("select count(*) from assets").fetchone()[0]
    assert jobs.step()
    with store.db(True) as d:
        rows = d.execute("select * from jobs where profile='nano'").fetchall()
        assert len(rows) == 2
        for r in rows:
            assert r["state"] == "pending"
            assert r["tries"] == 1
        assert d.execute("select count(*) from assets").fetchone()[0] == assets_before


def test_single_asset_falls_back_to_individual(nano_env, monkeypatch):
    """Un asset Nano isolé n'est pas groupé : transcription individuelle."""
    sid = nano_env
    monkeypatch.setenv("NANO_GROUP_TEST", "ok")
    aid = make_clip(sid, 0)
    assert jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs where asset=?", (aid,)).fetchone()
        assert job["state"] == "completed"
        # Réponse individuelle du faux crispasr, sans grouping.
        assert job["result"] == "bonjour monde"
        assert d.execute("select count(*) from assets").fetchone()[0] == 1


def test_technical_assets_are_typed_and_hidden(nano_env, monkeypatch):
    """#102 : l'asset technique est typé 'tech-', exclu de pending_groups et
    des listings utilisateur."""
    sid = nano_env
    monkeypatch.setenv("NANO_GROUP_TEST", "ok")
    make_clip(sid, 0)
    make_clip(sid, 5.5)
    assert jobs.step()
    with store.db() as d:
        tech = d.execute("select id from assets where id like 'tech-%'").fetchall()
        assert len(tech) == 1
        tech_id = tech[0]["id"]
        # Exclu de pending_groups même avec un job pending.
        d.execute("update jobs set state='pending' where asset=?", (tech_id,))
        assert nano_group.pending_groups(d) == []


def test_wav_technical_written_atomically(nano_env, monkeypatch):
    """#102 : le WAV technique est publié atomiquement, sans tmp résiduel."""
    sid = nano_env
    monkeypatch.setenv("NANO_GROUP_TEST", "ok")
    make_clip(sid, 0)
    make_clip(sid, 5.5)
    assert jobs.step()
    hot = store.root() / "hot"
    assert not list(hot.glob("tmp-tech-*"))
    tech = [p for p in hot.iterdir() if p.name.startswith("tech-")]
    assert len(tech) == 1
    with wave.open(str(tech[0]), "rb") as w:
        assert w.getnframes() > 0


def test_recover_jobs_cleans_orphan_technical_assets(nano_env, monkeypatch):
    """#102 : après un crash pendant le grouping, recover_jobs supprime
    l'asset technique orphelin sans second grouping implicite."""
    sid = nano_env
    monkeypatch.setenv("NANO_GROUP_TEST", "ok")
    aid1 = make_clip(sid, 0)
    aid2 = make_clip(sid, 5.5)
    # Simule un crash : crée un groupe puis laisse les jobs en running.
    with store.db(True) as d:
        group = nano_group.pending_groups(d)[0]
        aid, job_id = nano_group.build_group_asset(d, group)
    assert aid.startswith("tech-")
    with store.db() as d:
        assert d.execute(
            "select count(*) from assets where id like 'tech-%'"
        ).fetchone()[0] == 1
    jobs.recover_jobs()
    with store.db() as d:
        # L'asset technique orphelin est supprimé (WAV + ligne + runtime).
        assert d.execute(
            "select count(*) from assets where id like 'tech-%'"
        ).fetchone()[0] == 0
        assert not (store.root() / "hot" / aid).exists()
        # Les jobs originaux sont de nouveau pending, WAV originaux intacts.
        states = {
            r["asset"]: r["state"]
            for r in d.execute("select asset,state from jobs where profile='nano'")
        }
        assert states[aid1] == "pending"
        assert states[aid2] == "pending"
        for a in (aid1, aid2):
            assert (store.root() / "hot" / a).exists()
