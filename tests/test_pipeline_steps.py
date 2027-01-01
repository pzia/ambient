"""#180 phase 2 : handlers d'étapes export atomique, llm (template validé +
provider consenti) et stt (enqueue jobs existants). Tests sans réseau."""


import pytest

from ambient import access, core, pipeline, pipeline_steps, store
from ambient import api as api_mod
from ambient.config import Settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()
    pipeline.HANDLERS.clear()
    pipeline.register_handler("export", pipeline_steps.export_step)
    pipeline.register_handler("llm", pipeline_steps.llm_step)
    pipeline.register_handler("stt", pipeline_steps.stt_step)
    pipeline_steps._completion = None
    yield
    pipeline.HANDLERS.clear()
    pipeline_steps._completion = None


def make_session(d, body="Bonjour le monde"):
    sid = core.create(d, "Session")
    if body:
        core.change(
            d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert=body)
        )
    return sid


def make_step(kind, config=None, key=None, depends_on=None):
    return pipeline.PipelineStep(
        key=key or kind, kind=kind, config=config or {}, depends_on=depends_on or []
    )


# --- Export atomique (#180 phase 2a) ---


def test_export_atomic_and_idempotent(tmp_path):
    with store.db(True) as d:
        sid = make_session(d, "Contenu à exporter")
    step = make_step("export", {"directory": str(tmp_path), "name": "prod"})
    result = pipeline_steps.export_step(sid, step)
    target = tmp_path / "prod.txt"
    assert result["exported"] == "prod.txt"
    assert result["idempotent"] is False
    assert target.read_text() == "Contenu à exporter"
    # Second appel : idempotent (même contenu)
    result = pipeline_steps.export_step(sid, step)
    assert result["idempotent"] is True
    # Collision : contenu différent refusé
    with store.db(True) as d:
        core.change(
            d, sid, core.Edit(oid="e2", base=1, pos=0, before="", insert="MODIFIÉ ")
        )
    with pytest.raises(ValueError, match="Collision"):
        pipeline_steps.export_step(sid, step)
    # Pas de fichier .new résiduel
    assert not (tmp_path / "prod.txt.new").exists()


def test_export_requires_absolute_directory_and_valid_format(tmp_path):
    with store.db(True) as d:
        sid = make_session(d)
    with pytest.raises(ValueError, match="DirectoryRequis"):
        pipeline_steps.export_step(sid, make_step("export", {"directory": "relatif"}))
    with pytest.raises(ValueError, match="FormatInvalide"):
        pipeline_steps.export_step(
            sid, make_step("export", {"directory": str(tmp_path), "format": "pdf"})
        )


def test_export_uses_llm_production_when_present(tmp_path):
    with store.db(True) as d:
        sid = make_session(d, "Texte canonique")
        pipeline.define_pipeline(
            d,
            sid,
            [
                make_step("llm", key="llm"),
                make_step(
                    "export",
                    {"directory": str(tmp_path), "name": "export"},
                    key="export",
                    depends_on=["llm"],
                ),
            ],
        )
        # Simule une production LLM finalisée
        pipeline._store_terminal(
            d, sid, "llm", "completed", result={"text": "Production LLM"}
        )
    pipeline_steps.export_step(
        sid, make_step("export", {"directory": str(tmp_path), "name": "export"})
    )
    assert (tmp_path / "export.txt").read_text() == "Production LLM"


# --- LLM via template validé (#180 phase 2b) ---


def configure_llm(monkeypatch):
    api_mod.configure(
        Settings(
            allow_summary=True,
            providers=[{"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}],
            usage_provider={"summary": "alpha"},
        )
    )
    with store.db(True) as d:
        pattern = api_mod.analysis_mod.create_pattern(
            d,
            api_mod.analysis_mod.AnalysisPattern(
                name="résumé", instruction="Résume en français."
            ),
        )
        # #31 : validation humaine requise avant usage
        pattern = api_mod.analysis_mod.validate_pattern(d, pattern.id)
    return pattern


def test_llm_step_with_validated_template(monkeypatch):
    pattern = configure_llm(monkeypatch)
    captured = {}

    def fake_completion(payload, url, model):
        captured["payload"] = payload
        captured["url"] = url
        return "résumé produit"

    monkeypatch.setattr(pipeline_steps, "_completion", fake_completion)
    with store.db(True) as d:
        sid = make_session(d, "Verbatim de réunion")
    step = make_step("llm", {"pattern_id": pattern.id, "provider": "alpha"})
    result = pipeline_steps.llm_step(sid, step)
    assert result["text"] == "résumé produit"
    assert result["pattern_id"] == pattern.id
    assert result["pattern_version"] == 1
    assert result["status"] == "proposed"
    assert result["input_sha256"]
    # Le transcript est en message user (donnée), la consigne en system
    assert captured["payload"]["messages"][0]["role"] == "system"
    assert captured["payload"]["messages"][1] == {
        "role": "user",
        "content": "Verbatim de réunion",
    }
    assert captured["url"] == "https://a.example.org/v1"


def test_llm_step_requires_consent_and_known_template(monkeypatch):
    pattern = configure_llm(monkeypatch)
    # Provider configuré mais consentement retiré
    api_mod.configure(
        Settings(
            allow_summary=False,
            providers=[{"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}],
            usage_provider={"summary": "alpha"},
        )
    )
    with store.db(True) as d:
        sid = make_session(d)
    with pytest.raises(ValueError, match="ConsentementRequis"):
        pipeline_steps.llm_step(
            sid, make_step("llm", {"pattern_id": pattern.id, "provider": "alpha"})
        )
    # Template inconnu
    api_mod.configure(
        Settings(
            allow_summary=True,
            providers=[{"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}],
            usage_provider={"summary": "alpha"},
        )
    )
    with pytest.raises(ValueError, match="TemplateInconnu"):
        pipeline_steps.llm_step(sid, make_step("llm", {"pattern_id": "inconnu"}))


# --- STT qualité 3 (#180 phase 2c) ---


def test_stt_step_enqueues_existing_jobs_system():
    with store.db(True) as d:
        sid = make_session(d)
        d.execute("insert into assets(id,sid,source) values('a1',?,'mic')", (sid,))
        d.execute("insert into assets(id,sid,source) values('a2',?,'mic')", (sid,))
        # a2 a déjà un job turbo : ne doit pas être réenqueue
        d.execute(
            "insert into jobs(asset,profile,state) values('a2','turbo','completed')"
        )
    result = pipeline_steps.stt_step(sid, make_step("stt", {"profile": "turbo"}))
    assert result["profile"] == "turbo"
    assert result["count"] == 1
    assert result["queued"][0]["asset"] == "a1"
    with store.db() as d:
        jobs = d.execute(
            "select asset,profile,state from jobs where profile='turbo' order by asset"
        ).fetchall()
        assert [j["asset"] for j in jobs] == ["a1", "a2"]
        assert jobs[0]["state"] == "pending"
