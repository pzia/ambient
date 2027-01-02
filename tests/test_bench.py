"""#200 : ``ambient bench`` — tests CI avec fixtures locales et moteurs simulés.

Aucun téléchargement de corpus ou de poids : les fixtures synthétiques sont
générées localement de façon déterministe et les moteurs simulés sont
étiquetés. La base, la configuration et les files réelles de l'utilisateur
restent intactes (environnement isolé et restauré).
"""

import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

from ambient import bench, store
from ambient.scoring import errors, normalize


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "real-data"))
    store.init()


def test_scoring_shared():
    # Normalisation documentée : casefold + mots \w+, distances additionnées.
    assert normalize("Bonjour, LE Monde!") == "bonjour le monde"
    assert errors("a b".split(), "a b".split()) == 0.0
    assert errors("a b".split(), "a c".split()) == 0.5
    assert errors([], []) == 0.0


def test_materialize_corpus_deterministic(tmp_path):
    m1 = bench.materialize_corpus(tmp_path / "a")
    m2 = bench.materialize_corpus(tmp_path / "b")
    sha1 = [s["sha256"] for s in m1["segments"]]
    sha2 = [s["sha256"] for s in m2["segments"]]
    assert sha1 == sha2  # génération déterministe
    assert m1["version"] == m2["version"]
    assert m1["licence"] and m1["origin"]


def test_manifest_validation(tmp_path):
    corpus = tmp_path / "corpus"
    bench.materialize_corpus(corpus)
    manifest = bench.load_and_verify_manifest(corpus)
    assert manifest["schema"] == bench.MANIFEST_SCHEMA
    # Checksum incompatible → erreur actionnable
    manifest["segments"][0]["sha256"] = "0" * 64
    (corpus / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(bench.BenchError, match="Checksum"):
        bench.load_and_verify_manifest(corpus)
    # Manifeste absent
    with pytest.raises(bench.BenchError, match="absent"):
        bench.load_and_verify_manifest(tmp_path / "vide")
    # Schéma non supporté
    bench.materialize_corpus(corpus)
    manifest = json.loads((corpus / "manifest.json").read_text())
    manifest["schema"] = 999
    (corpus / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(bench.BenchError, match="Schéma"):
        bench.load_and_verify_manifest(corpus)


def test_simulated_bench_structure_and_metrics():
    result = bench.run_bench(profiles=["tiny", "nano"], simulated=True)
    by_profile = {p["profile"]: p for p in result["profiles"]}
    assert by_profile["tiny"]["status"] == "executed"
    assert by_profile["tiny"]["simulated"] is True  # moteur simulé étiqueté
    # Profils non demandés explicitement « not_run »
    assert by_profile["2b"]["status"] == "not_run"
    assert by_profile["parakeet"]["status"] == "not_run"
    # WER attendu sur les fixtures : seg-ton-2 perd un mot (« synthétiques »)
    metrics = by_profile["tiny"]["metrics"]
    assert metrics["wer"] == pytest.approx(1 / 6)
    assert metrics["cer"] == pytest.approx(13 / 41)
    assert metrics["rtf"] is None  # latence simulée : RTF non mesuré
    assert metrics["audio_seconds"] == pytest.approx(4.5)
    assert metrics["executed_segments"] == 3
    # Provenance complète, sans chemins absolus
    provenance = result["provenance"]
    assert provenance["ambient_version"]
    assert provenance["corpus_version"]
    assert provenance["hardware"]["cpu_count"]


def test_bench_preserves_real_environment():
    # Une session « réelle » existe avant le bench
    with store.db(True) as d:
        from ambient import core

        sid = core.create(d, "Session réelle")
    real_xdg = os.environ["XDG_DATA_HOME"]
    bench.run_bench(profiles=["tiny"], simulated=True)
    assert os.environ["XDG_DATA_HOME"] == real_xdg  # environnement restauré
    with store.db() as d:
        row = d.execute("select title from sessions where id=?", (sid,)).fetchone()
        assert row["title"] == "Session réelle"  # base réelle intacte


def test_real_mode_marks_missing_models_blocked():
    # Sans modèles installés, le mode réel marque « blocked » au lieu d'échouer
    result = bench.run_bench(profiles=["tiny"], simulated=False)
    tiny = next(p for p in result["profiles"] if p["profile"] == "tiny")
    assert tiny["status"] == "blocked"
    assert tiny["reason"] == "model_unavailable"
    assert tiny["simulated"] is False


def test_unknown_profile_rejected():
    with pytest.raises(bench.BenchError, match="Profil inconnu"):
        bench.run_bench(profiles=["inconnu"], simulated=True)


def test_reports_written_without_private_paths(tmp_path):
    result = bench.run_bench(profiles=["tiny"], simulated=True)
    out = tmp_path / "out"
    bench.write_reports(result, out)
    assert (out / "bench.json").is_file()
    assert (out / "rapport.md").is_file()
    content = (out / "bench.json").read_text() + (out / "rapport.md").read_text()
    assert str(tmp_path) not in content  # aucun chemin absolu fuité
    assert "synthétique ne démontre ni la qualité" in content  # limites documentées
    # Les textes de références ne sont pas exportés (contenus exclus)
    assert "deux tons synthétiques" not in content


# --- #200 phase 2 : téléchargement explicite d'un corpus public ---


def _make_corpus_zip(tmp_path: Path) -> Path:
    """Archive ZIP de corpus valide pour les tests (aucun réseau en CI)."""

    corpus = tmp_path / "corpus-src"
    bench.materialize_corpus(corpus)
    archive = tmp_path / "corpus.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for f in sorted(corpus.iterdir()):
            zf.write(f, f.name)
    return archive


def test_download_and_extract_corpus(tmp_path, monkeypatch):

    # Pas de réseau en CI : le téléchargement est simulé par une copie locale
    archive = _make_corpus_zip(tmp_path)

    def fake_download(url, dest):
        assert url == "https://example.test/corpus.zip"
        shutil.copy(archive, dest)

    monkeypatch.setattr(bench, "_download_archive", fake_download)
    result = bench.run_bench(
        profiles=["tiny"],
        corpus_url="https://example.test/corpus.zip",
        simulated=True,
    )
    tiny = next(p for p in result["profiles"] if p["profile"] == "tiny")
    assert tiny["status"] == "executed"
    assert tiny["simulated"] is True
    assert result["provenance"]["corpus_version"] == "synthetic-fixtures-2027-01"


def test_corpus_url_rejects_non_http_scheme():
    with pytest.raises(bench.BenchError, match="URL de corpus non supportée"):
        bench.run_bench(
            profiles=["tiny"], corpus_url="file:///etc/passwd", simulated=True
        )


def test_corpus_url_and_dir_mutually_exclusive(tmp_path):
    with pytest.raises(bench.BenchError, match="pas les deux"):
        bench.run_bench(
            profiles=["tiny"],
            corpus_dir=tmp_path,
            corpus_url="https://example.test/c.zip",
            simulated=True,
        )


def test_extract_rejects_path_traversal(tmp_path):

    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../evil.txt", "pwn")
    with pytest.raises(bench.BenchError, match="non autorisé"):
        bench.extract_corpus_archive(archive, tmp_path / "out")


def test_extract_rejects_invalid_zip(tmp_path):
    archive = tmp_path / "notzip.zip"
    archive.write_bytes(b"pas un zip")
    with pytest.raises(bench.BenchError, match="ZIP"):
        bench.extract_corpus_archive(archive, tmp_path / "out")


def test_download_url_scheme_validation_direct(tmp_path):
    with pytest.raises(bench.BenchError, match="URL de corpus non supportée"):
        bench._download_archive("ftp://example.test/corpus.zip", tmp_path / "c.zip")


def test_rejected_nonempty_is_scored_separately(monkeypatch):
    def truncated(job, threads):
        raise bench.jobs.EmptyTranscript(
            [{"type": "commit", "words": [{"text": "test"}]}],
            "TINY.INCOMPLETE_TRANSCRIPT",
        )

    monkeypatch.setattr(bench.jobs, "available", lambda *a: True)
    monkeypatch.setattr(bench.jobs, "infer", truncated)
    segments = bench.run_bench(["tiny"])["profiles"][0]["segments"]
    assert all(s["quality_code"] == "TINY.INCOMPLETE_TRANSCRIPT" for s in segments)
    assert not any(s["empty_on_speech"] for s in segments)


@pytest.mark.parametrize("name", ["fr-en", "fr-vits-nc"])
def test_public_source_pinned_local_mock(name, monkeypatch, tmp_path):
    import hashlib
    from dataclasses import replace

    from ambient import bench_sources as src

    spec = src.SOURCES[name]
    filename = next(iter(spec.files))
    raw = b"synthetic fake"
    metadata = json.dumps(
        {
            spec.audio_field: "/producer/" + Path(filename).name,
            spec.text_field: "essai local",
            "hyp_text": "mauvaise hypothèse",
        }
    ).encode()
    spec = replace(
        spec,
        metadata_sha256=hashlib.sha256(metadata).hexdigest(),
        files={filename: hashlib.sha256(raw).hexdigest()},
    )
    monkeypatch.setitem(src.SOURCES, name, spec)
    requests = []

    def download(url, dest, limit):
        requests.append(url)
        dest.write_bytes(metadata if url.endswith(".jsonl") else raw)

    def convert(path, target):
        assert path.read_bytes() == raw
        bench._write_wav(target, 1000, "silence")
        return 1000

    monkeypatch.setattr(src, "download", download)
    monkeypatch.setattr(src, "convert", convert)
    result = bench.run_bench(["tiny", "nano"], simulated=True, source=name)
    assert requests == [f"{spec.url}/{spec.metadata}", f"{spec.url}/{filename}"]
    assert spec.revision in result["provenance"]["corpus_version"]
    assert result["provenance"]["corpus_licence"] == spec.licence
    assert result["profiles"][0]["segments"] == result["profiles"][1]["segments"]
    assert result["profiles"][0]["segments"][0]["reference_words"] == 2
    assert "essai local" not in json.dumps(result)
    raw = b"changed"
    with pytest.raises(bench.BenchError, match="Checksum source"):
        bench.run_bench(source=name, simulated=True)
    metadata = b"changed"
    with pytest.raises(bench.BenchError, match="Checksum incompatible"):
        bench.run_bench(source=name, simulated=True)


def test_common_voice_local_only(monkeypatch, tmp_path):
    from ambient import bench_sources as src

    def convert(path, target):
        bench._write_wav(target, 100, "silence")
        return 100

    monkeypatch.setattr(src, "convert", convert)
    monkeypatch.setattr(src, "download", lambda *a: pytest.fail("network"))
    (tmp_path / "clips").mkdir()
    entries = ["client_id\tpath\tsentence"]
    for i in range(21):
        name = f"common_voice_fr_{i}.mp3"
        entries.append(f"private-id\t{name}\ttexte confidentiel")
        (tmp_path / "clips" / name).write_bytes(b"fixture")
    tsv = tmp_path / "test.tsv"
    tsv.write_text("\n".join(entries))
    result = bench.run_bench(common_voice=tmp_path, simulated=True)
    assert result["profiles"][0]["metrics"]["executed_segments"] == 20
    assert "private-id" not in json.dumps(result)
    assert "confidentiel" not in json.dumps(result)
    tsv.write_text("path\tsentence\n../out.mp3\ttest")
    with pytest.raises(bench.BenchError, match="test.tsv"):
        bench.run_bench(common_voice=tmp_path, simulated=True)


def test_sources_exclusive_and_offline(monkeypatch):
    from ambient import bench_sources as src

    monkeypatch.setattr(src, "download", lambda *a: pytest.fail("network"))
    with pytest.raises(bench.BenchError, match="seule source"):
        bench.run_bench(source="fr-en", corpus_url="https://example.test/a")
    with pytest.raises(bench.BenchError, match="inconnue"):
        bench.run_bench(source="invalid")
    bench.run_bench(source="fixtures", simulated=True)


def test_real_path_configured_profiles_with_fake_engine(monkeypatch):
    with store.db(True) as d:
        cfg = store.settings(d)
        cfg.profiles = ["tiny", "nano"]
        cfg.threads = 3
        d.execute("update config set value=?", (cfg.model_dump_json(),))

    def infer(job, threads):
        with store.db() as d:
            assert job["profile"] in store.settings(d).profiles
            assert not d.execute("select 1 from jobs where state='pending'").fetchone()
        assert threads == 3
        return ("test", []) if job["profile"] == "tiny" else None

    monkeypatch.setattr(bench.jobs, "available", lambda *a: True)
    monkeypatch.setattr(bench.jobs, "infer", infer)
    result = bench.run_bench()
    assert [p["status"] for p in result["profiles"][:2]] == ["executed", "blocked"]
    with store.db() as d:
        assert store.settings(d) == cfg
        assert not d.execute("select 1 from jobs").fetchone()


def test_refuse_external_audio_and_missing_licence(tmp_path):
    corpus = tmp_path / "local"
    m = bench.materialize_corpus(corpus)
    for field, value, message in [
        ("licence", "", "licence"),
        ("file", "../x", "non autorisé"),
    ]:
        data = dict(m)
        if field == "file":
            data["segments"][0]["file"] = value
        else:
            data[field] = value
        (corpus / "manifest.json").write_text(json.dumps(data))
        with pytest.raises(bench.BenchError, match=message):
            bench.load_and_verify_manifest(corpus)


def test_cli_default_public_and_simulated_offline(monkeypatch, tmp_path):
    requested = []

    def prepare(directory, source, common_voice):
        requested.append(source)
        bench.materialize_corpus(directory)

    monkeypatch.setattr(bench.bench_sources, "prepare", prepare)
    monkeypatch.setattr(bench.jobs, "available", lambda *a: False)
    bench.main(output=str(tmp_path / "bench"))
    bench.main(simulated=True, output=str(tmp_path / "offline"))
    assert requested == ["fr-en"]
