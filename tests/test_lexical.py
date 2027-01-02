"""Glossary observations are local, bounded and do not replay old transcripts."""

import os
import subprocess
import sys
import uuid

import pytest

from ambient import bench, core, glossary, lexical, store, tiny_context


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    with store.db(True) as d:
        yield d


def edit(d, sid, pos, before, insert, origin="human"):
    op = core.Edit(
        oid=uuid.uuid4().hex,
        base=core.session(d, sid)["rev"],
        pos=pos,
        before=before,
        insert=insert,
    )
    core.change(d, sid, op, origin)
    return op


def session(d, text):
    sid = core.create(d)
    edit(d, sid, 0, "", text)
    return sid


@pytest.mark.parametrize(
    "old,new,expected",
    [
        ("Mme Dupont", "Mme Dupond", ("Dupont", "Dupond")),
        ("à Bois", "à Blois", ("Bois", "Blois")),
        ("🚲 metre", "🚲 mètre", ("metre", "mètre")),
        ("la sociéété", "la société", ("sociéété", "société")),
        ("un saint gobin ici", "un Saint-Gobain ici", ("saint gobin", "Saint-Gobain")),
        ("l’ecole ici", "l’école ici", ("l’ecole", "l’école")),
        ("! parler de Dupont", "! parler de Dupond", None),
        ("@Dupont", "@Dupond", None),
        ("Avec #Dupont", "Avec #Dupond", None),
        ("du café", "du cafe\u0301", None),
        ("un matin", "un beau matin", None),
        ("une phrase", "une", None),
    ],
)
def test_minimal_editor_diff(database, old, new, expected):
    d = database
    sid = session(d, old)
    pos = len(os.path.commonprefix([old, new]))
    suffix = len(os.path.commonprefix([old[pos:][::-1], new[pos:][::-1]]))
    op = edit(d, sid, pos, old[pos : len(old) - suffix], new[pos : len(new) - suffix])
    core.change(d, sid, op)
    assert core.session(d, sid)["body"] == new
    assert [
        (s["term"], s["replacement"]) for s in glossary.correction_suggestions(d)
    ] == ([expected] if expected else [])


def test_stabilize_rebase_and_undo(database):
    d = database
    sid = session(d, "Paris Dupont")
    edit(d, sid, 6, "Dupont", "D")
    assert not glossary.correction_suggestions(d)
    edit(d, sid, 7, "", "up")
    edit(d, sid, 9, "", "ond")
    (s,) = glossary.correction_suggestions(d)
    assert (s["term"], s["replacement"]) == ("Dupont", "Dupond")
    edit(d, sid, 0, "", "À ", "chronological")
    edit(d, sid, 13, "d", "t")
    assert not glossary.correction_suggestions(d)
    edit(d, sid, 8, "Dupont", "Dubois", "upgrade")
    assert not glossary.correction_suggestions(d)


def test_deduplicate_and_expire(database, monkeypatch):
    d = database
    now = lexical.time.time()
    for _ in range(2):
        sid = session(d, "Paris Paris")
        edit(d, sid, 0, "Paris", "Reims")
        edit(d, sid, 6, "Paris", "Reims")
    (s,) = glossary.correction_suggestions(d)
    assert (s["sessions"], s["occurrences"]) == (2, 4)
    glossary.reject_suggestion(d, s["seq"])
    assert not lexical._sessions(d)
    edit(d, sid, 6, "Reims", "Tours")
    assert glossary.correction_suggestions(d)
    monkeypatch.setattr(lexical.time, "time", lambda: now + lexical.TTL + 1)
    assert not glossary.correction_suggestions(d)
    lexical.purge(d)
    assert not lexical._sessions(d)
    assert core.session(d, sid)["body"] == "Reims Tours"
    assert d.execute("select count(*) from ops").fetchone()[0] == 7


def test_only_validated_context_and_private_transport(database):
    d = database
    sid = session(d, "Paris")
    edit(d, sid, 0, "Paris", "Tours")
    assert not tiny_context.terms(d)
    glossary.accept_suggestion(d, glossary.correction_suggestions(d)[0]["seq"])
    assert not lexical._sessions(d)
    glossary.add_entry(d, "École")
    glossary.add_entry(d, "école")
    terms = tiny_context.terms(d)
    assert terms == ["école", "Tours"]
    with tiny_context.options(terms, {}) as opts:
        assert "Tours" not in repr(opts)
        fd = opts["pass_fds"][0]
        code = "import os;print(os.read(int(os.environ['AMBIENT_TINY_CONTEXT_FD']),2048).decode())"
        assert (
            subprocess.check_output([sys.executable, "-c", code], **opts)
            .decode()
            .splitlines()
            == terms
        )
    with pytest.raises(OSError):
        os.fstat(fd)
    with tiny_context.options([], {tiny_context.FD: "4"}) as opts:
        assert opts == {"env": {}}
    for i in range(40):
        glossary.add_entry(d, "é" * 75 + str(i))
    terms = tiny_context.terms(d)
    assert len(terms) <= 32 and len("\n".join(terms).encode()) <= 2048


def test_term_measurement():
    assert bench._term_counts(
        ["Île", "Git", "Saint-Denis"], "Une île à Saint-Denis", "île île GitHub"
    ) == {"expected": 2, "hits": 1, "extra": 1}
    with pytest.raises(bench.BenchError):
        bench.run_bench(simulated=True, compare_glossary=True)


def test_paired_bench_runs_same_pcm_and_hides_terms(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    received = []

    def infer(job, threads):
        with store.db() as d:
            active = store.settings(d).tiny_glossary
            assert tiny_context.terms(d) == ["secret"]
        received.append((job["sha"], active))
        return ("secret" if active else "", [])

    monkeypatch.setattr(bench, "_comparison_terms", lambda: ["secret"])
    monkeypatch.setattr(bench.jobs, "available", lambda *a: True)
    monkeypatch.setattr(bench.jobs, "infer", infer)
    result = bench.run_bench(["tiny"], compare_glossary=True)
    assert len(received) == 6
    assert [(sha, not active) for sha, active in received[:3]] == received[3:]
    assert result["glossary_comparison"]["context"]["extra"] == 3
    assert "secret" not in repr(result)
    assert "secret" not in bench._markdown_report(result)
    with store.db() as d:
        assert not tiny_context.terms(d)
        assert not store.settings(d).tiny_glossary
