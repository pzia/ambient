import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from ambient import access, api, core, jobs, store
from ambient.diagnostics import doctor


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


def is_generic(schema):
    if not isinstance(schema, dict) or not schema:
        return True
    if "$ref" in schema or "anyOf" in schema or "oneOf" in schema:
        return False
    if schema.get("type") == "array":
        return is_generic(schema.get("items", {}))
    return (
        schema.get("type") == "object"
        and schema.get("additionalProperties") is True
        and not schema.get("properties")
    )


def test_openapi_success_responses_are_specific():
    api.app.openapi_schema = None
    schema = api.app.openapi()
    methods = {"get", "post", "put", "delete", "patch"}
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method not in methods:
                continue
            content = operation["responses"]["200"].get("content", {})
            assert content, (method, path)
            for mime, response in content.items():
                assert not is_generic(response.get("schema")), (method, path, mime)
    audio = schema["paths"]["/api/v1/audio/{aid}"]["get"]["responses"]["200"][
        "content"
    ]
    events = schema["paths"]["/api/v1/sessions/{sid}/events"]["get"]["responses"][
        "200"
    ]["content"]
    assert set(audio) == {"audio/wav"}
    assert set(events) == {"text/event-stream"}


def test_transcript_and_listing_preserve_core_shapes():
    with store.db(True) as d:
        sid = core.create(d, "Session typée", active=1.5)
        core.change(
            d,
            sid,
            core.Edit(
                oid="init",
                base=0,
                pos=0,
                before="",
                insert="@Amelie : Bonjour #projet\n! Note",
            ),
        )
        d.execute("update sessions set pin=1 where id=?", (sid,))
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values('a',?,'mic',0,1000,'x')",
            (sid,),
        )
        expected = core.transcript(d, sid)
        expected_list = store.rows(
            d, "select id,title,rev,pin,active,created from sessions order by id desc"
        )
        # #115 phase 1 : la liste expose aussi is_open (aucune cible ouverte ici)
        for item in expected_list:
            item["is_open"] = False
    c = client()
    actual = c.get(f"/api/v1/sessions/{sid}").json()
    assert actual == jsonable_encoder(expected)
    assert type(actual["pin"]) is int
    assert type(actual["passages"][0]["purged"]) is int
    listing = c.get("/api/v1/sessions").json()
    assert listing == jsonable_encoder(expected_list)
    assert type(listing[0]["pin"]) is int


def test_doctor_response_preserves_report_shape():
    expected = doctor()
    c = client()
    actual = c.get("/api/v1/status").json()
    for key in ("disk_free", "pending_oldest_age_s"):
        expected.pop(key)
        actual.pop(key)
    assert actual == jsonable_encoder(expected)
    assert "2b" in actual["models"]
    assert "two_b" not in actual["models"]


def test_engine_comparison_preserves_profile_aliases():
    with store.db(True) as d:
        sid = core.create(d)
        d.execute("insert into assets(id,sid,source) values('a',?,'mic')", (sid,))
        d.execute(
            "insert into jobs(asset,profile,state,result) values('a','tiny','completed','texte')"
        )
    expected = jobs.compare_engines("a")
    actual = client().get("/api/v1/assets/a/compare").json()
    assert actual == jsonable_encoder(expected)
    assert "2b" in actual
    assert "two_b" not in actual


def test_operation_events_preserve_ops_shape():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour"),
        )
        expected = store.rows(
            d, "select rev,origin,payload from ops where sid=? order by rev", sid
        )
    events = api.changes(sid, 0)
    assert [event.model_dump(mode="json") for event in events] == expected
