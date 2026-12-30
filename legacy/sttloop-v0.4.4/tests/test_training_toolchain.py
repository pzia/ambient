from pathlib import Path
import sttloop.training as training


def _exe(path: Path, body: str):
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)


def test_words_existing_skips_fstsymbols_and_uses_preferred_tools(tmp_path, monkeypatch):
    export = tmp_path / "export"
    model = tmp_path / "model"
    out = tmp_path / "out"
    bindir = tmp_path / "openfst-bin"
    ngrdir = tmp_path / "ngram-bin"
    bindir.mkdir(); ngrdir.mkdir()
    export.mkdir(); (export / "lm_text.txt").write_text("bonjour\n")
    (model / "graph").mkdir(parents=True)
    (model / "am").mkdir(); (model / "conf").mkdir()
    (model / "graph" / "Gr.fst").write_bytes(b"old")
    (model / "graph" / "words.txt").write_text("<eps> 0\n[unk] 2\nbonjour 1\n")
    marker = tmp_path / "fstsymbols-called"
    _exe(bindir / "fstsymbols", f"touch {marker}; exit 99")
    _exe(bindir / "farcompilestrings", "printf new")
    _exe(bindir / "fstconvert", "cat")
    _exe(ngrdir / "ngramcount", "cat")
    _exe(ngrdir / "ngrammake", "cat")
    monkeypatch.setenv("STTLOOP_OPENFST_BIN_DIR", str(bindir))
    monkeypatch.setenv("STTLOOP_OPENGRM_BIN_DIR", str(ngrdir))
    monkeypatch.delenv("STTLOOP_OPENFST_LIB_DIRS", raising=False)
    monkeypatch.delenv("STTLOOP_OPENFST_NGRAM_LIB", raising=False)
    training.adapt_vosk_lm(export, model, out)
    assert not marker.exists()
    assert (out / "graph" / "Gr.fst").read_bytes() == b"new"
    assert (out / "graph" / "Gr.original.fst").read_bytes() == b"old"


def test_runtime_env_prepends_library_paths(tmp_path, monkeypatch):
    lib = tmp_path / "libfstngram.so.26"
    lib.write_bytes(b"x")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/old/lib")
    monkeypatch.setenv("LD_PRELOAD", "/old/preload.so")
    monkeypatch.setenv("STTLOOP_OPENFST_LIB_DIRS", "/new/lib:/new/ngram")
    monkeypatch.setenv("STTLOOP_OPENFST_NGRAM_LIB", str(lib))
    env = training._training_runtime_env()
    assert env["LD_LIBRARY_PATH"].startswith("/new/lib:/new/ngram:")
    assert env["LD_PRELOAD"].startswith(str(lib) + ":")


def test_oov_report_and_unknown_mapping(tmp_path, monkeypatch):
    export = tmp_path / "export"
    model = tmp_path / "model"
    out = tmp_path / "out"
    bindir = tmp_path / "openfst-bin"
    ngrdir = tmp_path / "ngram-bin"
    bindir.mkdir(); ngrdir.mkdir(); export.mkdir()
    (export / "lm_text.txt").write_text("bonjour transcript transcript monde\n", encoding="utf-8")
    (model / "graph").mkdir(parents=True)
    (model / "am").mkdir(); (model / "conf").mkdir()
    (model / "graph" / "Gr.fst").write_bytes(b"old")
    (model / "graph" / "words.txt").write_text("<eps> 0\nbonjour 1\n[unk] 2\n", encoding="utf-8")
    args_file = tmp_path / "far-args"
    _exe(bindir / "fstsymbols", "exit 99")
    _exe(bindir / "farcompilestrings", f"printf '%s\\n' \"$@\" > {args_file}; printf new")
    _exe(bindir / "fstconvert", "cat")
    _exe(ngrdir / "ngramcount", "cat")
    _exe(ngrdir / "ngrammake", "cat")
    monkeypatch.setenv("STTLOOP_OPENFST_BIN_DIR", str(bindir))
    monkeypatch.setenv("STTLOOP_OPENGRM_BIN_DIR", str(ngrdir))
    monkeypatch.delenv("STTLOOP_OPENFST_LIB_DIRS", raising=False)
    monkeypatch.delenv("STTLOOP_OPENFST_NGRAM_LIB", raising=False)

    training.adapt_vosk_lm(export, model, out)

    args = args_file.read_text(encoding="utf-8")
    assert "--fst_type=vector" in args
    assert "--unknown_symbol=[unk]" in args
    report = (export / "oov.txt").read_text(encoding="utf-8")
    assert "transcript\t2" in report
    assert "monde\t1" in report
    assert "bonjour\t" not in report


def test_oov_requires_unk_symbol(tmp_path):
    text = tmp_path / "lm_text.txt"
    words = tmp_path / "words.txt"
    report = tmp_path / "oov.txt"
    text.write_text("bonjour inconnu\n", encoding="utf-8")
    words.write_text("<eps> 0\nbonjour 1\n", encoding="utf-8")
    try:
        training._write_oov_report(text, words, report)
    except RuntimeError as exc:
        assert "[unk]" in str(exc)
    else:
        raise AssertionError("[unk] absent aurait dû être refusé")
