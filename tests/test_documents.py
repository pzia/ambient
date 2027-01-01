"""#31 : templates versionnés avec validation humaine avant activation et
génération de documents personnalisés traçables et exportables. Tests sans
réseau (completion injecté)."""

import json

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, pipeline_steps, providers, store
from ambient import api as api_mod
from ambient.analysis import AnalysisPattern
from ambient.config import Settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()
    yield


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def make_pattern(**kwargs) -> dict:
    base = {
        "name": "compte rendu",
        "instruction": "Rédige un compte rendu en français.",
        "output_structure": "markdown",
        "max_source_chars": 1000,
    }
    base.update(kwargs)
    return base


def configure_provider():
    api_mod.configure(
        Settings(
            allow_summary=True,
            providers=[
                {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}
            ],
            usage_provider={"summary": "alpha"},
        )
    )


def test_template_validation_workflow():
    """#31 : créé → proposed/inactif ; validation humaine → validé/actif ;
    rejet → rejected/inactif. Activation refusée sans validation."""
    c = client()
    created = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    assert created["status"] == "proposed"
    assert created["active"] is False
    # Activation refusée sans validation
    assert (
        c.put(
            f"/api/v1/analysis/patterns/{created['id']}/active", json={"active": True}
        ).status_code
        == 409
    )
    # Validation humaine
    validated = c.post(f"/api/v1/analysis/patterns/{created['id']}/validate").json()
    assert validated["status"] == "validated"
    assert validated["active"] is True
    # Rejet
    rejected = c.post(f"/api/v1/analysis/patterns/{created['id']}/reject").json()
    assert rejected["status"] == "rejected"
    assert rejected["active"] is False
    # 404 sur template inconnu
    assert c.post("/api/v1/analysis/patterns/inconnu/validate").status_code == 404
    assert c.post("/api/v1/analysis/patterns/inconnu/reject").status_code == 404


def test_legacy_pattern_without_status_is_validated_if_active():
    """Migration lazy : un pattern stocké avant #31 (sans ``status``) avec
    ``active=true`` est déduit « validated » à la lecture."""
    with store.db(True) as d:
        legacy = AnalysisPattern(name="legacy", instruction="Consigne")
        legacy.active = True
        payload = legacy.model_dump_json()
        payload = json.loads(payload)
        del payload["status"]  # simule un pattern stocké avant #31
        d.execute(
            "insert or replace into runtime values(?,?)",
            (f"analysis-pattern:{legacy.id}:v1", json.dumps(payload)),
        )
        from ambient import analysis as analysis_mod

        got = analysis_mod.get_pattern(d, legacy.id)
        assert got.status == "validated"
        assert got.active is True


def test_generate_document_traceable_and_exportable(tmp_path, monkeypatch):
    """#31 : un template validé produit un document traçable et exportable,
    le brut reste disponible hors ligne."""
    configure_provider()
    c = client()
    created = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    c.post(f"/api/v1/analysis/patterns/{created['id']}/validate")
    with store.db(True) as d:
        sid = core.create(d, "Réunion")
        core.change(
            d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Verbatim")
        )
    monkeypatch.setattr(
        providers, "_analysis_completion", lambda *a: "# Compte rendu\nPoints clés"
    )
    response = c.post(
        f"/api/v1/sessions/{sid}/documents/generate",
        json={"pattern_id": created["id"], "provider": "alpha", "format": "md"},
    )
    assert response.status_code == 200
    doc = response.json()
    assert doc["text"] == "# Compte rendu\nPoints clés"
    assert doc["pattern_id"] == created["id"]
    assert doc["pattern_version"] == 1
    assert doc["provider"] == "https://a.example.org/v1"
    assert doc["model"] == "m1"
    assert doc["format"] == "md"
    assert doc["input_sha256"]
    assert doc["status"] == "proposed"
    # Document stocké et listé (traçabilité)
    docs = c.get(f"/api/v1/sessions/{sid}/documents").json()
    assert any(d["kind"] == "document" for d in docs)
    # Le brut canonical est intact
    assert c.get(f"/api/v1/sessions/{sid}").json()["body"] == "Verbatim"
    # Export du document généré via le handler export #180
    result = pipeline_steps.export_step(
        sid,
        pipeline_steps.PipelineStep(
            key="export",
            kind="export",
            config={"directory": str(tmp_path), "name": "cr"},
        ),
    )
    assert result["exported"] == "cr.md" or result["exported"] == "cr.txt"
    exported = (tmp_path / result["exported"]).read_text()
    assert exported == "# Compte rendu\nPoints clés"


def test_generate_document_requires_validated_template_and_consent(monkeypatch):
    configure_provider()
    c = client()
    created = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Texte")
        )
    monkeypatch.setattr(providers, "_analysis_completion", lambda *a: "texte")
    # Template NON validé → 409
    response = c.post(
        f"/api/v1/sessions/{sid}/documents/generate",
        json={"pattern_id": created["id"]},
    )
    assert response.status_code == 409
    # Template validé mais consentement retiré → 409
    c.post(f"/api/v1/analysis/patterns/{created['id']}/validate")
    api_mod.configure(
        Settings(
            allow_summary=False,
            providers=[
                {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}
            ],
            usage_provider={"summary": "alpha"},
        )
    )
    response = c.post(
        f"/api/v1/sessions/{sid}/documents/generate",
        json={"pattern_id": created["id"], "provider": "alpha"},
    )
    assert response.status_code == 409
    # Session inconnue → 404 (consentement rétabli pour isoler ce cas)
    configure_provider()
    assert (
        c.post(
            "/api/v1/sessions/9999/documents/generate",
            json={"pattern_id": created["id"]},
        ).status_code
        == 404
    )
