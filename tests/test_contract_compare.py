"""Tests du script de comparaison de contrats OpenAPI."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy" / "compare_contract.py"


def run_compare(old: dict, new: dict) -> subprocess.CompletedProcess:
    old_file = Path("/tmp/old_contract.json")
    new_file = Path("/tmp/new_contract.json")
    old_file.write_text(json.dumps(old))
    new_file.write_text(json.dumps(new))
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(old_file), str(new_file)],
        capture_output=True,
        text=True,
    )


@pytest.fixture
def base_spec():
    return {
        "openapi": "3.1.0",
        "paths": {
            "/api/v1/sessions": {
                "get": {
                    "operationId": "list_sessions",
                    "parameters": [
                        {"name": "q", "in": "query", "required": False},
                        {"name": "offset", "in": "query", "required": False},
                    ],
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "id": {"type": "integer"},
                                                "title": {"type": "string"},
                                            },
                                            "required": ["id"],
                                        },
                                    }
                                }
                            }
                        }
                    },
                },
                "post": {
                    "operationId": "create_session",
                    "responses": {"200": {"description": "OK"}},
                },
            },
            "/api/v1/status": {
                "get": {
                    "operationId": "get_status",
                    "responses": {"200": {"description": "OK"}},
                }
            },
        },
    }


def test_identical_specs_pass(base_spec):
    result = run_compare(base_spec, base_spec)
    assert result.returncode == 0
    assert "aucune rupture" in result.stdout


def test_additive_new_path_passes(base_spec):
    new = json.loads(json.dumps(base_spec))
    new["paths"]["/api/v1/new"] = {
        "get": {"operationId": "new_op", "responses": {"200": {"description": "OK"}}}
    }
    result = run_compare(base_spec, new)
    assert result.returncode == 0


def test_additive_new_optional_param_passes(base_spec):
    new = json.loads(json.dumps(base_spec))
    new["paths"]["/api/v1/sessions"]["get"]["parameters"].append(
        {"name": "limit", "in": "query", "required": False}
    )
    result = run_compare(base_spec, new)
    assert result.returncode == 0


def test_additive_new_response_field_passes(base_spec):
    new = json.loads(json.dumps(base_spec))
    props = new["paths"]["/api/v1/sessions"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["items"]["properties"]
    props["new_field"] = {"type": "string"}
    result = run_compare(base_spec, new)
    assert result.returncode == 0


def test_removed_path_fails(base_spec):
    new = json.loads(json.dumps(base_spec))
    del new["paths"]["/api/v1/status"]
    result = run_compare(base_spec, new)
    assert result.returncode == 1
    assert "Chemin supprimé" in result.stderr


def test_removed_operation_fails(base_spec):
    new = json.loads(json.dumps(base_spec))
    del new["paths"]["/api/v1/sessions"]["post"]
    result = run_compare(base_spec, new)
    assert result.returncode == 1
    assert "Opération supprimée" in result.stderr


def test_added_required_param_fails(base_spec):
    new = json.loads(json.dumps(base_spec))
    new["paths"]["/api/v1/sessions"]["get"]["parameters"].append(
        {"name": "required_new", "in": "query", "required": True}
    )
    result = run_compare(base_spec, new)
    assert result.returncode == 1
    assert "Paramètre requis ajouté" in result.stderr


def test_removed_response_code_fails(base_spec):
    new = json.loads(json.dumps(base_spec))
    # Ajoute d'abord un code 404 à l'original
    old = json.loads(json.dumps(base_spec))
    old["paths"]["/api/v1/status"]["get"]["responses"]["404"] = {
        "description": "Not Found"
    }
    # Puis le supprime dans le nouveau
    result = run_compare(old, new)
    assert result.returncode == 1
    assert "Code de réponse supprimé" in result.stderr


def test_removed_response_property_fails(base_spec):
    old = json.loads(json.dumps(base_spec))
    # Ajoute une propriété à l'original
    old["paths"]["/api/v1/sessions"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["items"]["properties"]["extra"] = {"type": "string"}
    result = run_compare(old, base_spec)
    assert result.returncode == 1
    assert "Propriété supprimée" in result.stderr


def test_added_required_property_fails(base_spec):
    new = json.loads(json.dumps(base_spec))
    schema = new["paths"]["/api/v1/sessions"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["items"]
    schema["properties"]["new_req"] = {"type": "string"}
    schema["required"].append("new_req")
    result = run_compare(base_spec, new)
    assert result.returncode == 1
    assert "Propriété requise ajoutée" in result.stderr


def test_generic_response_object_refinement_passes(base_spec):
    old = json.loads(json.dumps(base_spec))
    new = json.loads(json.dumps(base_spec))
    old["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {
            "application/json": {
                "schema": {"type": "object", "additionalProperties": True}
            }
        }
    }
    new["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {"ready": {"type": "boolean"}},
                    "required": ["ready"],
                }
            }
        }
    }
    result = run_compare(old, new)
    assert result.returncode == 0


def test_generic_response_array_item_ref_passes(base_spec):
    old = json.loads(json.dumps(base_spec))
    new = json.loads(json.dumps(base_spec))
    old_schema = old["paths"]["/api/v1/sessions"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    old_schema["items"] = {"type": "object", "additionalProperties": True}
    new_schema = new["paths"]["/api/v1/sessions"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    new_schema["items"] = {"$ref": "#/components/schemas/Session"}
    new["components"] = {
        "schemas": {
            "Session": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            }
        }
    }
    result = run_compare(old, new)
    assert result.returncode == 0


def test_generic_response_refinement_to_scalar_fails(base_spec):
    old = json.loads(json.dumps(base_spec))
    new = json.loads(json.dumps(base_spec))
    old["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {
            "application/json": {
                "schema": {"type": "object", "additionalProperties": True}
            }
        }
    }
    new["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {"application/json": {"schema": {"type": "string"}}}
    }
    result = run_compare(old, new)
    assert result.returncode == 1


def test_generic_response_union_refinement_passes(base_spec):
    old = json.loads(json.dumps(base_spec))
    new = json.loads(json.dumps(base_spec))
    old_schema = old["paths"]["/api/v1/sessions"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    old_schema["items"] = {"type": "object", "additionalProperties": True}
    new_schema = new["paths"]["/api/v1/sessions"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    new_schema["items"] = {
        "oneOf": [
            {"$ref": "#/components/schemas/First"},
            {"$ref": "#/components/schemas/Second"},
        ]
    }
    new["components"] = {
        "schemas": {
            name: {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            }
            for name in ("First", "Second")
        }
    }
    result = run_compare(old, new)
    assert result.returncode == 0


def test_unspecified_json_to_stream_documentation_passes(base_spec):
    old = json.loads(json.dumps(base_spec))
    new = json.loads(json.dumps(base_spec))
    old["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {"application/json": {"schema": {}}}
    }
    new["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {
            "audio/wav": {"schema": {"type": "string", "format": "binary"}}
        }
    }
    result = run_compare(old, new)
    assert result.returncode == 0


def test_typed_json_removal_still_fails(base_spec):
    old = json.loads(json.dumps(base_spec))
    new = json.loads(json.dumps(base_spec))
    old["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {"ready": {"type": "boolean"}},
                }
            }
        }
    }
    new["paths"]["/api/v1/status"]["get"]["responses"]["200"] = {
        "content": {
            "audio/wav": {"schema": {"type": "string", "format": "binary"}}
        }
    }
    result = run_compare(old, new)
    assert result.returncode == 1
    assert "Type MIME supprimé" in result.stderr


def test_invalid_json_fails():
    old_file = Path("/tmp/old_invalid.json")
    new_file = Path("/tmp/new_invalid.json")
    old_file.write_text("{invalid json")
    new_file.write_text("{}")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(old_file), str(new_file)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2


def test_wrong_args_fails():
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True
    )
    assert result.returncode == 2
